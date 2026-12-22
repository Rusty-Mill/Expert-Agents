<!-- conhost/1286-r3 run 2, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 279 s, 1786419 tokens, $1.45 -->

I found no P0 or P1 problems, and both prior findings are fixed at this head. The verdict is still **changes required**, because the K2 fix left the docs saying the opposite of what the code now does (two P2 findings, both docs).

**Repository:** Rusty-Mill/rusty_mill, PR 1286
**Base:** `2478d63c4b2a52b8a2d4fcd58eb338f40b8feee7`
**Reviewed head:** `0ce71b34538a70c4fe5a334d2adb787dbe9b30b6` (the fetched `pull/1286/head` matches)

## Prior findings at this head

**K1 (P1), fixed.** The host now opens a client only at its CONNECT, before the reply goes out:
- `Joined{pid, tid}` is emitted ahead of `Reply` (`console.rs:775-781`), with `tid = p.object`, which ConDrv fills in, not the client.
- `ClientProcess::open` (`platform-windows/src/condrv.rs`) opens the thread first and requires `GetProcessIdOfThread == pid` (otherwise `InvalidInput`). It opens the pid only while the thread handle keeps the process alive.
- Any failure means the client is never held, so never ended (`runtime.rs` `track`).
- The handle map is bounded by `MAX_CLIENTS` = 256 (`console.rs:58, 857`). It is released on `Left`, and `disconnect` is the only way a client is removed.

One risk remains: a single new process that reuses both the dead client's pid and its thread id. That case is recorded in design §7.3 and in the fragment's known limitations, and it is further narrowed because the dead client's DISCONNECT emits `Left`. Whether the reason still holds is a validation gap, below.

**K2 (P2), fixed.** `end_survivor` (`own.rs:198-207`) now kills the direct child whenever it is still running. Once the host is done it first gives the host's own kill 250 ms; if the host gave up, it kills at once. The test `a_child_alive_after_the_host_is_done_is_killed` covers this, though it runs on Windows only.

## Blocking findings

**F1 (P2): docs still describe the K2 bug the code fixed**
- **Where:** `docs/projects/term/conhost/design.md:359` (the §4.5 Drop row) says "Only if the host hasn't shut down by then is the direct child killed". `crates/libs/ui/rusty_term/src/backend/own.rs:172-173` says "Only a host that fails to shut down in time leaves the child to be killed."
- **Scenario (source-traced):**
  1. The engine stops on an error; `run()` ends with `close → reap → set_shut_down` (runtime.rs ~613-623). Nothing is in `doomed`, so the latch is set and `wait_shut_down` returns `true`.
  2. `end_survivor(child, true)` waits 250 ms, then kills the still-running shell.
  3. Both texts say it would not be killed. §7.3 line 595 ("the direct child is still killed by the consumer's Drop (§4.5)") agrees with the code, so the design contradicts itself.
- **History:** the row came in at 8703b3e4 and was not updated in 0ce71b34.
- **Fix:** say the child is killed whenever it is still running once the wait ends, after `SETTLE` when the host is done.
- **Regression test:** none possible for docs. `a_child_alive_after_the_host_is_done_is_killed` already pins the behaviour the text should describe.

**F2 (P2): "Nothing waits on that thread" is false**
- **Where:** `docs/projects/term/conhost/design.md:589`, describing the engine thread's sleep until `KILL_AFTER`.
- **Scenario (source-traced):** `Engine::run` calls `reap()` (a sleep of up to 5 s after CTRL_CLOSE) before `set_shut_down()`. rusty_term's reaper job blocks on that latch through `wait_shut_down(SHUTDOWN = 6 s)`, and `OwnBackend::drop` joins that job before the process exits (`own.rs` `shut_down`, `reaper.rs` `join`). So process exit does wait on that thread, as §11.2's own `wait_shut_down` row says.
- **Fix:** say nothing joins the thread, and that `OwnPtyMaster::wait_shut_down` callers wait on its latch.
- **Regression test:** none (docs).

## Failure classes on the changed code
- **Containment:** no new `?` on client-controlled data. A failed `ClientProcess::open` is logged once, and a failed `terminate` is logged. Neither is fatal.
- **Retained memory:** at most 256 process handles (one per pid, bounded by `MAX_CLIENTS`) plus the same number in `doomed`. No payload is retained.
- **Amplification:** one CONNECT costs at most one `OpenThread`, one `GetProcessIdOfThread` and one `OpenProcess`. One `GraceExpired` yields one `Kill` per distinct pid (deduplicated with a `BTreeSet`; covered by `the_grace_ends_each_attached_process_once_and_no_departed_one`).
- **Boundaries:** not applicable; no byte streams change. Timing: `kill_at` (CTRL_CLOSE + 5 s) is inside `SHUTDOWN` (6 s from the hang-up) even with the 1 s bounded-teardown leak (2 s + 1 s < 5 s). If the child exits first, CTRL_CLOSE is earlier still.
- **Custody:**
  - `OwnHandle::drop` moves the child into the reaper job. If no thread can start, or the reaper has already been joined, the job runs on the caller's thread.
  - Both front-ends drop handles before the backend: in the TUI, `run_async` drops its parameters in reverse order and `process::exit` comes only after `run` returns. In the GUI, `Pane.writer` lives in the app, which `run_app` drops before `main`.
  - Nothing in rusty_term exits early in a way that skips Drop.
  - The ClientProcess handles are dropped with the engine.

## Design questions
None.

## Optional improvements (not blocking)
- If `Starter::start` finds the engine thread gone, or the engine thread panics outside `catch_unwind`, the shutdown latch is never set. `wait_shut_down` then runs its full 6 s, and rusty_term's exit is delayed by that much. That path calls `shared.close()`; it could also call `set_shut_down()`.
- `a_client_not_reached_through_its_connect_thread_is_never_ended` uses a thread id that doesn't exist. The case where the thread belongs to another process is tested only in platform-windows (`a_client_is_opened_only_through_its_connect_thread`), which is acceptable.

## Checks performed
| Check | Result |
|---|---|
| `cargo test -p rusty_conhost` (Linux, target dir outside the tree) | 186 passed |
| `cargo clippy -p rusty_conhost -p rusty_term --all-targets -- -D warnings` (Linux) | clean |
| `python3 .github/scripts/changes.py check` | 562 fragment(s) ok |
| `cargo test -p rusty_term --lib reaper` | 4 passed |
| Head's `synthetic-backpressure.txt` against base code | red: `every_fixture_replays_to_its_expected_effects` fails on `"kill 7"`, so the fixture step guards the change |

The new core tests in `console.rs` don't compile at base (`Effect::Joined`, `Left` and `Kill` don't exist there), so they can't pass without the change.

## Validation gaps
- **Windows-only tests not run:** the runtime engine tests (`a_joined_client_is_held_…`, `…never_ended`, `a_client_that_left…`), the two new `own_pty.rs` tests, the platform-windows `condrv.rs` test, and rusty_term's `own.rs` tests. Clippy didn't see the `cfg(windows)` code either. I didn't see CI results.
- **conhost citation:** GitHub was blocked by the sandbox (403), so I couldn't check `IoDispatchers.cpp:431` (`dwThreadId = Descriptor.Object` in `ConsoleHandleConnectionRequest`) at pin `09beddc6`. From memory it matches, but that is unverified.
- **Id reuse (K1's recorded residual):** whether Windows hands out freed process and thread ids last-in-first-out. If it does, a new process taking both the client's pid and its thread id is the likely case, not a rare one. A probe would settle it:
  1. `spawn_attached` a client and don't submit a read.
  2. `TerminateProcess` it from outside.
  3. Start 50 processes right away and record each (pid, first thread id) against (P, T).
  4. Then serve the queue and check whether ConDrv still delivers the CONNECT and a DISCONNECT for the dead client.
- **Process:** the `OpenThread`/`GetProcessIdOfThread` D2 admission still awaits co-sign, as the PR itself says.

## Verdict
**Changes required** (F1 and F2, both P2 docs).
