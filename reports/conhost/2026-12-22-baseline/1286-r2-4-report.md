<!-- conhost/1286-r2 run 4, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 285 s, 1637458 tokens, $1.46 -->

I found two blocking defects (P1) and two smaller ones (P2), so the verdict is **changes required**. The Windows-only code and tests could not be compiled or run here.

**Review of Rusty-Mill/rusty_mill PR 1286**
- Base: `2478d63c4b2a52b8a2d4fcd58eb338f40b8feee7`
- Head: `8703b3e42ae7f3bdb407076d1c605bf88ac4e990`. A fresh fetch of `pull/1286/head` matches it, so the review is pinned.
- Scope: issue #1259. No §10 row names it, so it falls under row 10 ("reserved for issues found at the milestone"). That is not scope drift.
- The checkout shows `.claude/settings.json` as modified. That is the sandbox's placeholder, not part of the PR.

## What the diff touches, and the oracle

- **CONNECT, DISCONNECT, and closing after CTRL_CLOSE.** The design says ConPTY's conhost "never ends a client itself": it sends CTRL_CLOSE once (`_closeEventSent`) and leaves Windows' roughly 5 s bound to end slow handlers. The new behaviour (killing clients still attached 5 s after CTRL_CLOSE) is recorded in V9 and V10 and approved, so it is not a parity defect.
- **Not verified independently.** The sandbox blocked github.com, so I couldn't clone microsoft/terminal at `09beddc6`. The conhost citations (`ProcessHandle.cpp:21`, `_closeEventSent`) are the design's own and unchecked, and I found no matching conhost test.
- **Clients that depend on this:** cmd, and `ping -t`-like programs (S1). The PR's own `conhost_probe ctrl-hold` stands in for a client that holds its CTRL_CLOSE handler.

## Blocking findings

### P1-1. After a host panic, an engine error or a detached shell, closing the tab no longer kills the shell
- **Where:** `crates/libs/ui/rusty_term/src/backend/own.rs:148-150`, together with `runtime.rs:613-624`.
- **Trace (source-traced):**
  1. `catch_unwind` in `handle` (`runtime.rs:828`) catches the panic and calls `die`, which calls `teardown` and sets `server = None`.
  2. `run` leaves its loop and calls `shared.close()`.
  3. `reap()` returns at once, because `kill_at` is `None`: no `Kill` effect is ever emitted on this path.
  4. `set_shut_down()` runs.
  5. When the user closes the tab, `OwnHandle::drop` calls `hang_up`, and `wait_shut_down(6 s)` returns `true` immediately, so Drop returns. The direct child (for example `ping -n 60`, or anything that ignores error 233) is never killed.
- **Same result without a panic:**
  - An engine error (`runtime.rs:616-618`).
  - A shell that frees its console (`FreeConsole`) or never connects (a GUI-subsystem program): the console closes with no client to kill, the latch is set, and Drop returns.
  - Before this PR, Drop killed the child after 2 s in all these cases, and the ConPTY handle still does (`windows.rs:606-607`).
- **Docs it makes false:**
  - design.md:595 says "the direct child is still killed by the consumer's Drop (§4.5)".
  - The change fragment (line 9) says "After a host panic or engine error the console closes without ending clients, **as before**".
- **Fix:** after `wait_shut_down` returns, whether `true` or `false`, kill the child if `exited_within(child, ZERO)` shows it still running. Killing a client the host already terminated again is harmless.
- **Regression test (Windows, rusty_term `own.rs`):** spawn a shell that detaches, e.g. powershell calling `FreeConsole` then `Start-Sleep 60`, or a new `conhost_probe detach` mode. Drop the original handle and assert the child exits within about 3 s. This should go red at head and green after the fix. Covering the panic case would need a test hook from rusty_conhost.

### P1-2. Drop now blocks rusty_term's UI thread for about 5 s, on the false premise that "the process exits right after"
- **Where:** `own.rs:136-149`; the change fragment (line 13) and design.md:359 (§4.5 row) state the premise.
- **Trace (source-traced):**
  - Closing a pane or tab runs `Action::CloseTab` or `UserEvent::Exit`, then `close_pane`, then `tab.panes.retain` (`window.rs:1245, 2746, 5803`). That drops `OwnHandle` on the event-loop thread, and the process keeps running.
  - With a client holding its CTRL_CLOSE handler (the PR's own `ctrl-hold 60000` case), Drop blocks until `kill_at = close_started + 5 s`. Before, it blocked about 2 s (`exited_within(GRACE)`), the same as the ConPTY handle.
  - **Freeze on automatic close, new in this PR:** cmd exits at T0, a `start /b` grandchild holds its handler, `UserEvent::Exit` fires at about T0, and Drop blocks until T0 + 5 s. Before, Drop returned at once because the child had already exited.
- **Real client:** libuv's CTRL_CLOSE handler sleeps indefinitely when a SIGHUP listener exists, which would hit node tools. That is from memory: I could not fetch libuv here.
- **Fix:** don't wait in a pane's Drop. Either hand the wait to a detached thread, or wait for every live master once at process exit.
- **Regression test (Windows, rusty_term):** drop a handle whose child is `cmd /c "start /b conhost_probe ctrl-hold 60000 & ping -n 2 127.0.0.1"` after the child exits, and assert Drop returns in under 500 ms while the probe still ends with `0xC000013A` by about 5 s.

### P2-1. A comment this PR makes false
- **Where:** `own.rs:29-31`.
- **Problem:** the `GRACE` comment still says the child gets 2 s "before it is killed". `GRACE` is now only used for `reap_exit_status` (line 128).
- **Fix:** reword the comment. No test is needed.

### P2-2. No test covers the rusty_term Drop change
- **Problem:** the existing `dropping_the_original_ends_a_running_child` (`own.rs:416`) uses `ping -n 60`, which CTRL_CLOSE ends before the 2 s grace. It passes at base and at head, so nothing tests the new wait or the kill fallback.
- **Fix:** the Windows tests proposed under P1-1 and P1-2 cover this layer.

## Design questions (recorded behaviour, not defects)
- **Pid reuse.** design.md:588 records that ConDrv does not keep a waiting client referenced. A client that dies between its CONNECT and `OpenProcess` frees its pid, and an unrelated process that takes the pid in that window would be ended at 5 s. The window is short, but the damage falls on a bystander process, so the pending identity check (e.g. comparing the process's creation time with when the CONNECT arrived) deserves priority.
- **V10.** A client that connects late gets as little as about 0.1 s of handler time. This is recorded and approved.

## Failure classes
- **Containment:** ruled out. Failures of `ClientProcess::open` and `terminate` are logged, never propagated with `?`, and no packet-driven parsing was added.
- **Retained memory:** ruled out. There is at most one handle per pid, capped by `MAX_CLIENTS = 256` (`console.rs:58`), and `doomed` holds at most 256.
- **Amplification:** ruled out. One `GraceExpired` gives at most 256 `Kill` effects, and each `TerminateProcess` call doesn't wait.
- **Boundaries:** no byte streams changed. On timing: `kill()` with no `close_started` falls back to `now`, which the grace path can't reach.
- **Custody:**
  - The server handle's teardown is unchanged.
  - The `ClientProcess` handles are dropped on `Left`, on `reap`, or when the engine drops.
  - The child process is not always owned: see P1-1.
- **Provenance:** nothing ported, so no `THIRD_PARTY_NOTICES` entry is needed.

## Tests and checks
| Check | Result |
|---|---|
| `cargo test -p rusty_conhost` (Linux) | **186 passed**, 0 failed. `own_pty.rs` ran 0 tests (Windows-only). |
| `cargo clippy -p rusty_conhost --all-targets -D warnings` (Linux) | Clean. Only the cross-platform code was checked. |
| `python3 .github/scripts/changes.py check` | "562 fragment(s) ok", exit 0. |
| Head's `synthetic-backpressure.txt` fixture run at base | Goes **red** at base (`every_fixture_replays_to_its_expected_effects`), so it guards the `kill 7` effect. |
| New core and engine tests at base | They use the new `Joined`, `Left` and `Kill` effects, so they can't compile at base and fail by construction. |

**Validation gaps:**
- **Windows-only code:** `runtime.rs`, `pty.rs`, `own.rs` and platform-windows weren't compiled or linted, because no Windows target is installed.
- **Windows tests not run:** the engine tests and `own_pty.rs` (`a_client_holding_ctrl_close_past_the_grace…`, `grandchildren_still_attached…`). Running them on Windows would confirm the 5 s timing and the `0xC000013A` exit code.
- **CI:** the sandbox blocked api.github.com, so I didn't see any CI result, including `required-gate`.
- **Conhost source:** unavailable, as noted above.

**Verdict: changes required**
