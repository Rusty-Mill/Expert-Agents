<!-- conhost/1286-r2 run 1, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 245 s, 1506212 tokens, $1.30 -->

I'm requesting changes on PR 1286. Rusty-Mill/rusty_mill PR 1286, base `2478d63c4b2a52b8a2d4fcd58eb338f40b8feee7`, reviewed head `8703b3e42ae7f3bdb407076d1c605bf88ac4e990` (the fetched `pull/1286/head` matches it). There is one blocking defect: when rusty_term closes a tab, it can now leave the shell process running.

## Blocking findings

### F1 (P1): rusty_term no longer kills the direct child once the host reports shutdown, so after a host panic or engine error the child runs on

**Where:** `crates/libs/ui/rusty_term/src/backend/own.rs:143-156`, together with `crates/libs/ui/rusty_conhost/src/runtime.rs:613-622` (`Engine::run`) and `runtime.rs:942-950` (`Engine::die`). The docs that disagree with the code are `docs/projects/term/conhost/design.md:595` (§7.3), `design.md:943` (`wait_shut_down`) and the change fragment's "Known limitations".

**Trigger:** a console panic in `handle`, or any `turn()` error. **Trace (source-traced):**
1. A panic goes `die` → `teardown` and sets `server = None`. An engine error goes `teardown` from `run`. Either way, `run` then calls `shared.close()` and `reap()`. Since `kill_at` is `None` (no `GraceExpired`, no `Kill`), `reap` returns at once and `set_shut_down()` sets the shutdown latch. No CTRL_CLOSE was sent, because the close hadn't begun.
2. Later the user closes the tab. `close_tab_at` drops `Pane.writer`, the original handle, so `OwnHandle::drop` runs. It calls `hang_up()`, which does nothing because no engine is left. Then `wait_shut_down(6 s)` returns `true` immediately, and `drop` returns without killing anything.
3. A direct child that ignores the closed console's errors keeps running forever, with no console, no CTRL_CLOSE and no kill. `ping -t` is the S1 example the design itself uses for "ignores the errors".

At base, `drop` did `exited_within(child, GRACE)` and then `kill_single`, so the child was always gone within 2 s.

**The same bypass is reachable without a panic:**
- **The child detaches.** A direct child that calls `FreeConsole` sends DISCONNECT, which emits `Left`, so it is never `Kill`ed. The last DISCONNECT closes the console and sets the latch, and `drop` returns with the child still alive.
- **The open fails.** If `ClientProcess::open` fails for the direct child, it is logged and never tracked, with the same result.

**The docs claim the opposite:**
- §7.3, the new bullet: "the direct child is still killed by the consumer's Drop (§4.5)". This is false at head.
- The change fragment: "After a host panic or engine error the console closes without ending clients, **as before**". For the direct child this is not "as before".
- §11.2.2 says `wait_shut_down` returns once "every client still attached at its close has been ended". But the latch is also set after a panic or engine error, where nobody was ended. rusty_term's `drop` relies on exactly that contract.
- §4.5 ("Only if the host hasn't shut down by then is the direct child killed") contradicts §7.3 in the same PR.

**Required correction:** in `OwnHandle::drop`, keep the fallback no matter what `wait_shut_down` returns:

```rust
let _ = self.master.wait_shut_down(SHUTDOWN);
if exited_within(child, POLL_SLACK).is_none() { let _ = child.kill_single(Signal::Kill); }
```

`TerminateProcess` on a process the host is already ending doesn't change its first exit code, so `STATUS_CONTROL_C_EXIT` is kept. Then fix §4.5, §7.3, §11.2.2 and the fragment so they agree. Alternatively, keep a separate "clients ended" flag that `die` and the engine-error path don't set, and document it.

**Regression test (red at head, green at base and after the fix):** a rusty_term `own.rs` Windows test. Give `conhost_probe` a subcommand that calls `FreeConsole`, prints its pid and parks, and spawn it as the direct child. Drop the handle and assert the pid is gone within about 2.5 s. A rusty_conhost runtime test can cover the panic path too: after `PANIC_FOR_TEST`, the direct child must not be left running once the consumer's Drop has run.

## Design questions (documented behaviour that may hurt a real client)

- **The UI can now freeze for up to 5 s.** `OwnHandle::drop` runs on the GUI thread (`close_tab_at` → `Pane.writer`) and now blocks until 5 s after the hang-up whenever any client is still attached at the 2 s deadline. The documented cap is 6 s. Under ConPTY the same close blocks for 2 s (`windows.rs:593-612`). Any client whose CTRL_CLOSE handler runs long, or whose delivery is queued behind another handler, freezes rusty_term's window for about 5 s per closed tab. §4.5 records this, so it is not a defect. It is worth asking whether the wait should leave the UI thread.
- **A reused pid could be killed.** §7.3 records that a client can die between CONNECT and `OpenProcess`, its pid can be reused, and the unrelated process could then be terminated. It is listed as pending an identity check. The window is narrow, but the impact is killing an arbitrary process the user owns. It should stay tracked as a blocker before default-on.

## Optional improvements

- **Latch never set if the engine thread dies early.** In `Starter::start`, the "engine thread is gone" branch (`runtime.rs:534-538`) calls `shared.close()` but never `set_shut_down()`, and neither does an engine-thread panic outside `catch_unwind`. Drop then waits the full 6 s before falling back. Setting the latch in `Shared::close` for those paths would keep the 2 s behaviour. With F1 fixed, this only affects latency.
- **Stale test comment.** The doc comment on `dropping_the_original_ends_a_running_child` ("is killed after the grace") and its `< 5 s` bound no longer describe the 6 s Drop bound.

## Failure classes

- **Containment:** `Joined` is emitted only on a successful CONNECT, and the pid is the CONNECT descriptor's `Process`, which the driver fills in. A client therefore can't name another process. A refused CONNECT is covered by `a_client_joins_before_its_connect_reply_and_only_on_success`. No `?` was added on the new paths: `track`, `kill` and `reap` log failures and carry on.
- **Retained memory:** at most one `ClientProcess` handle per pid, bounded by the §6.1 client limit and released on `Left`. `doomed` is drained in `reap`. There is no payload buffering.
- **Amplification and boundaries:** not applicable. The diff adds no buffer, encoding or input path.
- **Custody:** broken; see F1. The server handle is fine: `teardown` still runs before `reap`, and the exit latch and EOF are set before the sleep.

## Parity and provenance

- **Parity:** the oracle is that conhost never terminates a client itself. This PR deliberately departs from that, and the divergence is recorded in §5.10 V9 and V10 with approval. Its reason (Windows' roughly 5 s CTRL_CLOSE bound) still holds as written. I could not cite conhost `path:line` myself; see the gaps below.
- **Provenance:** nothing is ported. The new Win32 calls and access rights (`OpenProcess`, `TerminateProcess`, `WaitForSingleObject`, `SYNCHRONIZE`, `WAIT_OBJECT_0`) are already admitted in `win32_surface.rs`.
- **Scope:** #1259 has no §10 row of its own; it is a follow-up issue rather than a planned PR. The changes stay within what the issue describes.

## Checks performed

| Check | Result |
|---|---|
| `cargo test -p rusty_conhost` (Linux, `CARGO_TARGET_DIR=$TMPDIR`) | **Pass**: 186 lib tests, including the 3 new core tests and the fixture replay. `own_pty` has 0 tests on Linux. |
| Head's `synthetic-backpressure.txt` fixture run against base code | **Red at base** (`every_fixture_replays_to_its_expected_effects` fails), so it guards `expect kill 7`. |
| New core tests at base | They can't compile at base (`Effect::Joined`, `Left` and `Kill` don't exist there), so they guard the new effects. |
| `cargo clippy -p rusty_conhost -p rusty_term --all-targets -- -D warnings` (Linux host) | **Pass.** This doesn't cover the `cfg(windows)` code. |
| Windows-target clippy | **Not run**: the `x86_64-pc-windows-*` std target isn't installed. |
| `python3 .github/scripts/changes.py check` | **Pass** (562 fragments ok). |

## Validation gaps

- **Windows-only tests not run**, so neither their pass nor their red-at-base was observed: the `runtime.rs` tests `a_joined_client_is_held_from_its_connect_and_ended_by_kill`, `the_shutdown_latch_waits_for_the_kill_and_is_bounded` and `a_client_that_left_is_let_go_and_never_ended`, and the `own_pty` tests `a_client_holding_ctrl_close_past_the_grace_is_ended_by_the_kill_bound` and `grandchildren_still_attached_are_ended_together_at_the_kill_bound`.
- **One new test may guard nothing.** `a_client_holding_ctrl_close_past_the_grace_is_ended_by_the_kill_bound` might also pass at base, if Windows' own roughly 5 s handler timeout ends the process with the same `0xC000013A`. A D4 run of that test at base settles it. The grandchild test is the one that really tells base and head apart (about 10 s against 5 s).
- **conhost source not checked.** Cloning microsoft/terminal at `09beddc6` was refused by the sandbox network proxy (github.com, 403). I couldn't verify the `ProcessHandle.cpp:21` citation in §7.3, or that conhost never calls `TerminateProcess` on a client during shutdown (`CloseConsoleProcessState` / `RundownAndExit`). That needs the clone or a reviewer with access.
- **Exit-code assumption unverified.** The claim that Windows ends a timed-out CTRL_CLOSE handler with `STATUS_CONTROL_C_EXIT` is author-reported. A probe settles it: `conhost_probe ctrl-hold 60000` under ConPTY, hang up, then record the exit code and time.
- **CI not seen.** I didn't observe `required-gate` or any other required check on this head.

## Verdict

**Changes required.**
