<!-- conhost/1286-r3 run 5, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 196 s, 1294312 tokens, $1.17 -->

# Review of Rusty-Mill/rusty_mill PR 1286: host ends clients still attached after the close grace (#1259)

**Verdict: changes required.** Both prior findings are fixed at this head. One new P2: the docs say the opposite of what the K2 fix does.

- **Repository:** Rusty-Mill/rusty_mill, PR **1286**
- **Base:** `2478d63c4b2a52b8a2d4fcd58eb338f40b8feee7`
- **Reviewed head:** `0ce71b34538a70c4fe5a334d2adb787dbe9b30b6`. The fetched `pull/1286/head` matches it, and the working tree is at that commit.

## Prior findings, re-checked

**K1 (P1), a client's process held without proof it is the CONNECT client: resolved** (source-traced).
- The core now sends `Joined{pid, tid}` before the CONNECT reply, and only when the CONNECT succeeds (`console.rs:775-781`). The pid and thread id come straight from the driver's descriptor (`runtime.rs:796-797`). The pid is truncated the same way the client table does it (`console.rs:876`).
- `ClientProcess::open` (`platform-windows/src/condrv.rs`):
  1. opens the CONNECT thread;
  2. requires that thread's process id to equal the pid;
  3. opens the process while the thread handle is still open.
- An open thread handle keeps its process object alive, so the pid can't be freed and reused between the check and the open. After that, the held process handle keeps the pid until `Left`, so `Kill{pid}` always reaches the process that connected.
- It fails closed: `track` only logs an error and never returns it to the caller. `kill` does nothing for a pid it isn't holding.
- What remains is a dead client whose pid and thread id are both reused by one new process before the host opens it. The fragment's "Known limitations" and §7.3 record this.
- Regression tests: `platform-windows/tests/condrv.rs::a_client_is_opened_only_through_its_connect_thread` and `runtime.rs::a_client_not_reached_through_its_connect_thread_is_never_ended`. Both use the new `open(pid, tid)` signature, so neither compiles at 8703b3e4. They are Windows-only and I couldn't run them.

**K2 (P2), the direct-child fallback skipped when the shutdown latch is set without a kill: resolved** (source-traced).
- `end_survivor` (`rusty_term/src/backend/own.rs:198-208`) always checks the child.
- If the host reports it is done, the child gets a 250 ms settle (`SETTLE`); if it hasn't exited by then, it is killed. If the host isn't done, it is killed at once.
- Regression test: `own.rs::a_child_alive_after_the_host_is_done_is_killed`. Under 8703b3e4's logic, `done = true` skipped the kill, so this test goes red there. Windows-only.

## Blocking findings

**F1 (P2): the docs say the shell is killed only when the host fails to shut down, but the code also kills it after the host shuts down.**
- **Where:**
  - `docs/projects/term/conhost/design.md:359` (§4.5 Drop row): "Only if the host hasn't shut down by then is the direct child killed".
  - `crates/libs/ui/rusty_term/src/backend/own.rs:172-173`: "Only a host that fails to shut down in time leaves the child to be killed."
- **Trace** (source-traced): after an engine error, `run()` closes the console and sets the shutdown latch without ending anyone (`runtime.rs:613-623`). So `wait_shut_down` returns `true`. `end_survivor(child, true)` then waits 250 ms and kills the shell (`own.rs:198-208`).
  - The code is right; the two sentences above describe 8703b3e4's behaviour, which K2 fixed.
  - They also contradict §7.3 in the same document (`design.md:595`, "the direct child is still killed by the consumer's Drop") and the fragment's "rusty_term still kills its own shell".
- **Fix:** reword both. For example: "Once the host is done (or after 6 s), a direct child still running after a 250 ms settle is killed: a done host hasn't necessarily ended it (engine error, failed end)."
- **Test:** none needed for a doc fix. `a_child_alive_after_the_host_is_done_is_killed` already pins the behaviour.

## Step 1: what the diff touches, and the conhost answer
- **CONNECT's thread id:** conhost's `ConsoleHandleConnectionRequest` reads `Descriptor.Process` as the pid and `Descriptor.Object` as the thread id. The design cites this as `IoDispatchers.cpp:431`. I'm citing it from memory: the sandbox denied the clone of microsoft/terminal at `09beddc6` (see validation gaps).
  - Conhost test: none found.
  - Client: none needed, since every client connects this way through kernelbase.
- **Ending clients at close:** conhost never ends a client itself. Windows ends a CTRL_CLOSE handler at about 5 s. This divergence is recorded in V9 and V10 (§5.10) with Nano's approval, and the reason still holds: a client that ignores the closed console's errors (S1, `ping -t`-like) would otherwise run on.
  - Conhost test: none, because the behaviour doesn't exist in conhost.
- **DISCONNECT and the grace timer:** unchanged.

## Step 2: failure classes
- **Containment:** a bad thread id, a pid that doesn't match, or a protected process only logs once per console (`runtime.rs:435-451`). `Kill` for a pid that isn't held does nothing. `terminate` errors are logged. Nothing new propagates up and tears the console down.
- **Retained memory:** `Engine::clients` holds one handle per pid. The core's client limit (`MAX_CLIENTS`, `console.rs:857`) bounds it, and the handle is dropped on `Left`. `doomed` only moves handles out of `clients`. No payload is retained.
- **Amplification:** one `GraceExpired` produces at most one kill per attached pid (deduplicated through a `BTreeSet`). The reaper starts one thread per closed pane. Each one waits at most about 6.25 s, and finished threads are pruned on the next `run`.
- **Boundaries:** there's no byte stream here. On timing: `kill_at` is CTRL_CLOSE + 5 s, which is always after the 2 s grace. A late client is ended with the rest (recorded in V10).
- **Custody:**
  - The shell is killed by `end_survivor` on every path. If the engine thread dies without setting the latch, `wait_shut_down` times out after 6 s and the shell is killed at once.
  - In the TUI, `reader` is dropped before `backend` at the end of `run_async`, so the join happens before `process::exit`. In the GUI, `run_app` returns, and `backend` is dropped when `main` returns.
  - The server handle's ownership is unchanged.

## Step 4: tests
- The new core tests use `Effect::Joined`, `Effect::Left` and `Effect::Kill`, none of which exist at base, so they can't pass there.
- I ran the head's `synthetic-backpressure.txt` against the base code: `every_fixture_replays_to_its_expected_effects` **FAILED** (executed). It guards the change.
- The engine, own_pty and rusty_term own.rs tests are Windows-only.

## Design questions
- `OpenThread`, `THREAD_QUERY_LIMITED_INFORMATION` and `GetProcessIdOfThread` are a new D2 admission. The design marks it "pending Nano's and Dottius's co-sign". Under the project's process that co-sign is a merge gate, not something I can settle.

## Optional improvements
- If a process the host has terminated takes more than 250 ms to finish exiting, `end_survivor` calls `kill_single` on it while it is still terminating. That can fail and print a misleading "can't be killed" line to stderr after the host modes are restored. Its exit code isn't affected.

## Checks run
| Check | Result |
|---|---|
| `cargo test -p rusty_conhost` (Linux, head) | 186 passed, 0 failed |
| `cargo clippy -p rusty_conhost --all-targets -- -D warnings` | clean |
| `cargo test -p rusty_term --lib reaper` | 4 passed |
| `python3 .github/scripts/changes.py check` | 562 fragments ok |
| Head fixture against base code | red, as expected |

## Validation gaps
- **Windows-only tests not run:** platform-windows `tests/condrv.rs`, the rusty_conhost engine tests in `runtime.rs`, `tests/own_pty.rs`, and rusty_term `own.rs`. That includes both K1 regression tests and the K2 test. Nor did I see any CI results.
- **Clippy for rusty_term:** not run on a Windows target.
- **Conhost citation:** the sandbox denied network access to github.com, so I couldn't check `IoDispatchers.cpp:431` at `09beddc6`.
- **Probe to settle the 250 ms settle:** a Windows run that ends a client blocked in a long I/O and measures how long `TerminateProcess` takes to complete, to confirm 250 ms is enough.

**Verdict: changes required** (F1, P2, docs only).
