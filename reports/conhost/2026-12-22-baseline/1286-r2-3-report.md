<!-- conhost/1286-r2 run 3, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 353 s, 2039092 tokens, $1.78 -->

# Review: Rusty-Mill/rusty_mill PR 1286, "end lingering clients 5 s after CTRL_CLOSE" (#1259)

- **Base:** `2478d63c4b2a52b8a2d4fcd58eb338f40b8feee7`
- **Reviewed head:** `8703b3e42ae7f3bdb407076d1c605bf88ac4e990`. `git fetch origin pull/1286/head` gives this SHA, so the review is pinned.
- **Scope:** 6 commits, 14 files. #1259 has no §10 row; it follows on from PR 8's lifetime row. The design edits (§4.5, §5.8, V9/V10, §7.3, §9.1, §11.2) all serve that issue, so there is no scope drift.

**Verdict: changes required.** One P1 and three P2 findings, all source-traced; the fixture-at-base check is the only executed trace.

## Step 1: what the diff touches, and conhost's answer

GitHub was blocked by the sandbox proxy (`deny network-outbound github.com:443`), so I could not clone microsoft/terminal at `09beddc6`. The citations below are recalled, not verified at the pinned commit; that is listed as a validation gap.

| Touched path | conhost under ConPTY | conhost test | Client that depends on it |
|---|---|---|---|
| CONNECT → `Joined{pid}` → `OpenProcess` | `ConsoleProcessList::AllocProcessData` builds a `ConsoleProcessHandle`, which opens the descriptor's pid (`src/host/ProcessHandle.cpp`, which the design cites as `:21`). The pid comes from ConDrv, not from the client. | None found | Every client |
| DISCONNECT → `Left{pid}` | `FreeProcessData` releases that handle | None found | Every client |
| Hang-up / `GraceExpired` → `Kill` | The VtIo hang-up leads to `CloseConsoleProcessState`: CTRL_CLOSE to every client, then `RundownAndExit`. conhost never calls `TerminateProcess` on a client. Already recorded as V9 and approved. | None found in VtIoTests | node-pty terminates the console's process list itself, which supports this design (from memory) |

No console API reply changes in this PR.

## Blocking findings

### 1. P1: rusty_term's Drop no longer kills a still-running direct child after a host panic or engine error
**Where:** `crates/libs/ui/rusty_term/src/backend/own.rs:148`, plus `design.md:595` and the change fragment, which now say something false.

**Trigger:** a panic in `console.handle`, or an engine I/O error, during normal running. Then the user closes the pane.

**Trace (source-traced):**
1. `Engine::handle` catches the panic. `die()` calls `teardown()`, which sets `server = None`.
2. `run()` leaves its loop and calls `shared.close()`. `reap()` returns at once, because `kill_at` is `None` (no `GraceExpired`, no `Kill`). `set_shut_down()` sets the latch (`runtime.rs:621-623`).
3. The engine-error path goes through `turn() Err → teardown()` and ends the same way.
4. Later, `OwnHandle::drop` calls `hang_up()`, then `wait_shut_down(6 s)`. That returns `true` immediately, and Drop returns without `kill_single`.
5. At base, `exited_within(child, GRACE)` and then `kill_single` killed it after 2 s.

**Result:**
- A direct child that ignores error 233 keeps running with no console after its pane is gone: `rusty_term -- ping -t host`, or a server writing to stdout.
- No one owns it: the custody class.
- The same early return skips the kill when the direct child never joined (a GUI program as the shell), detached itself, or couldn't be opened. In each case `Kill` is a no-op, the latch is set by about 2 s, and the child survives. The ConPTY backend kills it.

**Docs this makes false:**
- §7.3 (`design.md:595`), added by this PR: "the direct child is still killed by the consumer's Drop (§4.5)".
- The fragment: "After a host panic or engine error the console closes without ending clients, **as before**".
- The fragment: an unopenable client "**still** only gets CTRL_CLOSE". At base, an unopenable direct child was killed by Drop.

**Fix:** after `wait_shut_down`, whatever it returns, still run `if exited_within(child, Duration::ZERO).is_none() { let _ = child.kill_single(Signal::Kill); }`.
- This is harmless after a host kill: `TerminateProcess` on a process that is already ending fails and is ignored, and the exit code stays `STATUS_CONTROL_C_EXIT`.
- Then bring the §4.5 Drop row (`design.md:359`) into line with §7.3.

**Regression test (Windows, `own.rs` tests):**
- Spawn a direct child that never connects or that calls FreeConsole, or force the engine-error path.
- Drop the handle and assert the child has exited.
- It goes red at head and green with the fix.

### 2. P2: the rationale that "the process exits right after" is false; Drop runs on the GUI thread mid-session
**Where:** the change fragment line 13 ("rusty_term's close now waits … since the process exits right after"), `own.rs:136-142`, and `pty.rs` `wait_shut_down` docs.

**Trace (source-traced):**
- `OwnHandle` is dropped from `close_pane` (`gui/window.rs:1245`, "drops the PTY handle") and `close_tab_at` (`window.rs:1261`).
- Both run on the window's event thread when the user closes a pane or tab, or when the shell exits and its pane closes. The process keeps running.
- Suppose a client is still attached at 2 s, for example a slow CTRL_CLOSE handler or a `start /b` grandchild. Then the GUI thread blocks until the kill at about 5 s, where base blocked at most 2 s.
- Closing a tab drops its panes one after another. With 4 such panes that is about 4 × 5 s = 20 s, against about 8 s at base.

**A related stale sentence:** §7.3 (`design.md:589`) still says "Nothing waits on that thread". `wait_shut_down` and rusty_term's Drop both wait on it.

**Fix:** correct the fragment, the Drop doc comment and §7.3. The blocking itself is a design question (below).

### 3. P2: a code comment states the pid-pinning assumption the PR itself disproved
**Where:** `crates/libs/ui/rusty_conhost/src/console.rs:192-194`, the `Effect::Joined` doc: "while it waits on that reply its pid can't name another process".

**Conflict:** §7.3 says "**That assumption is false**". Commit 8703b3e reports a Beast run in which `OpenProcess` failed with ERROR_INVALID_PARAMETER. `ClientProcess::open`'s doc correctly carries the caveat.

**Fix:** reword the comment to match `ClientProcess::open`. Doc-only, so it needs no test.

### 4. P2: no test covers the rusty_term Drop change
**Where:** `own.rs:143-157`.

**Trace:** if Drop is reverted to base, every remaining test stays green.
- `dropping_the_original_ends_a_running_child` uses `ping -n 60`, which exits on CTRL_CLOSE, so it passes either way.
- `own_pty::grandchildren_still_attached_…` covers `OwnPtyMaster::wait_shut_down`, not whether rusty_term calls it.

**Required (Windows probe test in `own.rs`):**
- Run a shell with `start /b <probe> ctrl-hold 60000`, wait for `ready pid=`, and open the pid.
- Drop the handle and assert that the probe has ended when Drop returns.
- It goes red if Drop doesn't wait.

## Design questions (documented behaviour that may hurt a real client)
- **The 5 s GUI freeze (§4.5 Drop row, `SHUTDOWN` = 6 s).** The wait guards against the process exiting, but it also runs for every pane closed mid-session. Options:
  - wait only at process exit (an explicit shutdown hook);
  - or move the wait off the UI thread (a detached thread holding the master works while the process lives).
- **The pid-reuse window (§7.3, fragment "Known limitations").** A client killed from outside before the engine reads its CONNECT can lead the host to `TerminateProcess` an unrelated process that reuses the pid. It is recorded and pending the owner's decision. The impact is bounded by the host's own token, but under an elevated rusty_term that covers elevated processes. It is worth deciding before the feature is on by default.
- **D3 approval.** §11.2 says the D3 review of `ClientProcess` and `wait_shut_down` is still Dottius's to give.

## Failure classes (step 2)
- **Containment:** ruled out.
  - `OpenProcess` and `TerminateProcess` errors are logged and never use `?`.
  - A refused CONNECT emits no `Joined` (test `a_client_joins_before_its_connect_reply_and_only_on_success`).
  - A CONNECT with a short output buffer is refused before `Joined`, so a client that never attached isn't tracked.
- **Retained memory:** ruled out.
  - At most one handle per pid, and there are at most 256 clients (`MAX_CLIENTS`). `doomed` holds at most 256.
  - The Console stays alive through the `reap` sleep of 3 s at most, after `close()` has already cleared reads, writes and input.
- **Amplification:** ruled out. One `GraceExpired` makes at most 256 `TerminateProcess` calls. Each successful CONNECT makes one `OpenProcess`. There is no output expansion.
- **Boundaries:** not applicable. There is no new parsing or encoding, and the pid comes from the driver.
- **Custody:** finding 1 (direct child). The server handle path is unchanged. The engine-gone `Starter::start` branch calls `shared.close()` without `set_shut_down()`, so Drop waits the full 6 s before falling back. It is practically unreachable in production (see optional improvements).

## Tests at base (step 4)
- **`synthetic-backpressure.txt` (`expect kill 7`): red at base (executed).** Expected `[kill 7, close, eof]`, got `[close, eof]`. My first base run falsely passed: `git archive` gives the files old mtimes, so cargo called the build "Fresh" in a shared target dir and reran the head binary. The run with its own target dir is the valid one.
- **Changed and new core tests:** they reference `Joined`, `Left` and `Kill`, so they don't compile at base. The semantics are guarded by the fixture above.
- **`a_client_holding_ctrl_close_past_the_grace_is_ended_by_the_kill_bound` (Windows):** source-traced to pass at base. Windows itself ends a held handler at about 5 s with `STATUS_CONTROL_C_EXIT`, which falls inside its 2 s to 6.5 s window, so it guards nothing.
- **`grandchildren_still_attached_…`:** red at base. The second probe would live to about 10 s, and `wait_shut_down` doesn't exist there.

## Optional improvements
- Set the shutdown latch from a drop guard in `Engine::run` and in `Starter::start`'s engine-gone branch, so `wait_shut_down` holds its "returns once the console has closed" contract on every path.
- Drop or strengthen the single-holder Windows test. For example, assert that the kill comes from the host rather than from Windows, using two holders as the grandchild test does.

## Checks run
| Check | Result |
|---|---|
| `python3 .github/scripts/changes.py check` | Passed: "562 fragment(s) ok" |
| `cargo test -p rusty_conhost` (Linux, head) | Passed: 186 unit and fixture tests; 0 `own_pty` tests, which are Windows-only |
| `cargo clippy -p rusty_conhost --all-targets -- -D warnings` (Linux) | Clean |
| Head fixture against base code | Red as expected (above) |

## Validation gaps
- **No Windows target is installed.** I could not compile or test `runtime.rs` engine tests, `own_pty.rs`, rusty_term's `own.rs`, or the platform-windows `ClientProcess`/`sys` code.
- **No CI result seen.**
- **conhost source not verified** at `09beddc6`, because the network was blocked. The behaviours in the table are recalled. Line citations (`ProcessHandle.cpp`, `VtIo.cpp` / `CloseConsoleProcessState`) still need checking.
- **The 5 s handler bound, the exit code, and ConDrv's pid behaviour** rest on Windows evidence the author reported. Settling them needs a Windows run of `conhost_probe ctrl-hold` under the grandchild test, plus a D4 log.
