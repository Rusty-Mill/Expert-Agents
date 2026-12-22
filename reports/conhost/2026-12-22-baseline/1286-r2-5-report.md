<!-- conhost/1286-r2 run 5, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 243 s, 1255022 tokens, $1.28 -->

I found four defects, so the verdict is **changes required**. I couldn't reach the conhost source to confirm the parity points, so treat those as unverified (see the gaps at the end).

**Review of Rusty-Mill/rusty_mill PR #1286**
- Base: `2478d63c4b2a52b8a2d4fcd58eb338f40b8feee7`
- Head: `8703b3e42ae7f3bdb407076d1c605bf88ac4e990`. I fetched `pull/1286/head` and it matches. The base is the merge base.
- Scope: issue #1259, six commits, 14 files. When a console closes, the host now ends clients still attached 5 s after CTRL_CLOSE. It adds `ClientProcess` and `wait_shut_down`, and rusty_term's Drop now waits for the shutdown.

## What the diff touches

| Path | Behaviour at head | conhost under ConPTY | conhost test | Client that depends on it |
|---|---|---|---|---|
| CONNECT → `Joined{pid}` → `OpenProcess(TERMINATE\|SYNCHRONIZE)` | Opened before the reply, one handle per pid, at most 256 (`MAX_CLIENTS`) | Opens each client at connect (design cites `ProcessHandle.cpp:21`). I couldn't check this; see gaps | none found | every client |
| DISCONNECT → `Left{pid}` | Handle released when the pid's last connection goes | Process record freed at the last disconnect | none found | none specific |
| CTRL_CLOSE, then the 2 s deadline (`GraceExpired`), then `Kill` | `TerminateProcess(0xC000013A)` 5 s after the hang-up, once the server is closed | Never ends a client itself; Windows ends a CTRL_CLOSE handler at about 5 s. Recorded as divergence V9 and approved | none found | `ping -t`-like grandchildren (design scenario S1) |
| rusty_term `OwnHandle::drop` | `hang_up`, then `wait_shut_down(6 s)`; kills the child only if that times out | The ConPTY handle waits 2 s, then always calls `TerminateProcess` (`backend/windows.rs:604-608`) | n/a | the rusty_term UI |

## Blocking findings

### 1. P1: rusty_term no longer kills a direct child that isn't attached when the console closes, including after a host panic or engine error
- **Where:** `crates/libs/ui/rusty_term/src/backend/own.rs:143-155`. Design §7.3 at `design.md:595` says the opposite.
- **Trigger:** the shell process is running but not attached when the tab closes. Examples:
  - a GUI-subsystem program set as the shell, which never sends CONNECT;
  - a child that called `FreeConsole`, so its `Left` released the handle;
  - a child whose `ClientProcess::open` failed.
- **Trace with no client attached (source-traced):**
  1. Drop calls `hang_up`, and the core gets `HangUp`.
  2. `start_close` (`console.rs:723`) finds no clients and calls `close` at once. No `Kill` is emitted.
  3. The engine tears down. `run` (`runtime.rs:621-623`) calls `reap`, which returns because `kill_at` is `None`, then `set_shut_down`.
  4. `wait_shut_down` returns `true` and Drop returns. The child is never killed and outlives the tab.
- **Base behaviour:** `exited_within(child, GRACE)` and then `kill_single`, the same as the ConPTY handle.
- **Panic and engine-error path:** `die` and an engine error both lead to `teardown`, so the loop ends and `set_shut_down` runs with no client ended. Drop again returns without killing anything. The design says "the direct child is still killed by the consumer's Drop (§4.5)" here; that is now false. So on this failure path nobody ends the child, which breaks the custody rule.
- **Fix:** keep the safety net. After `wait_shut_down` returns, whatever it returns, kill the child if it is still running. A short `exited_within` first stops a race where the host's own `TerminateProcess` is still finishing.
- **Regression tests (Windows):**
  - A rusty_term `own.rs` test: a probe subcommand that calls `FreeConsole` and then sleeps. Drop the original and assert the pid is gone within about 2.5 s.
  - An `own_pty.rs` and rusty_term pair using `PANIC_FOR_TEST` with a child that ignores error 233.

### 2. P1: closing a pane or tab can freeze the UI for about 5 s
- **Where:** `own.rs:148` and `own.rs:37`, reached from `gui/window.rs:1245` (`tab.panes.retain`, which drops the handle) and `window.rs:1261` (`tabs.remove`). Both run on the event-loop thread.
- **Trigger:** any client still attached 2 s after CTRL_CLOSE. Examples: a handler that holds for 2–5 s, or a grandchild whose CTRL_CLOSE is queued behind another client's handler (the PR's own grandchild test sets this up).
- **Trace (source-traced):** Drop blocks until `reap` finishes at hang-up + 5 s. Base blocked at most 2 s, and returned at once if the direct child had already exited.
- **New trigger with no user action:** the direct child exits but a grandchild holds on. The pane auto-closes on EOF and Drop then blocks about 3 s more on the UI thread.
- **Stacking:** closing a window with N such tabs sends each hang-up only at that tab's Drop, so it takes N × about 5 s.
- **Wrong rationale:** the change fragment and the Drop doc comment justify the wait as "since the process exits right after". That is false for pane and tab close, which is the common path.
- **Fix:** move the wait off the UI thread. Hand the master and child to a detached reaper on pane and tab close. Block, up to 6 s, only on the process-exit path, for example by joining outstanding reapers at app exit.
- **Regression test:** drop the original while a held `ctrl-hold` grandchild is attached and assert Drop returns within about `GRACE`. Add a separate exit-path test asserting the grandchild is ended before exit.

### 3. P2: if the engine thread is gone at start, the shutdown latch is never set, so Drop waits the full 6 s
- **Where:** `runtime.rs:534-538` (`Starter::start` failure branch).
- **Trace (source-traced):** this branch calls `server.close()` and `shared.close()` but not `set_shut_down`. Drop then blocks 6 s on the UI thread before its kill; base waited 2 s. An engine thread that unwinds outside `catch_unwind` has the same effect.
- **Fix:** call `shared.set_shut_down()` in that branch. Better, set it from a drop guard in the engine thread's closure.
- **Regression test:** `prepare_with` with a spawn that loses the engine thread, then `start`, then assert `wait_shut_down(Duration::ZERO)` is true.

### 4. P2: one new test probably passes at base, so it guards nothing
- **Where:** `tests/own_pty.rs:384`, `a_client_holding_ctrl_close_past_the_grace_is_ended_by_the_kill_bound`.
- **Trace (source-traced):**
  - At base the direct child's CTRL_CLOSE is still delivered after the server closes. Per the design's S1 text, Windows' 5 s rule then ends the held handler.
  - Per the PR's own statement, that exit code is `STATUS_CONTROL_C_EXIT`.
  - So base also meets "≥ 2 s, < 6.5 s, 0xC000013A".
  - `grandchildren_still_attached_are_ended_together_at_the_kill_bound` does discriminate: at base the second probe lives to about 10 s.
- **Fix:** drop the test, relabel it as a non-regression check, or make it depend on the host's kill. A Windows run at base would confirm.

### 5. P2: design V10 describes a case that can't happen
- **Where:** `design.md:483` says "one connecting at 4.9 s gets about 0.1 s".
- **Trace (source-traced):** the server closes at most 2 s after the first hang-up or child exit (`GraceExpired` → `close`, `console.rs:688`). After that every packet is refused (`console.rs:758`), so no CONNECT is served at 4.9 s. A late client gets at least about 3 s after its CONNECT.
- **Fix:** reword to the case that does happen: a late client whose CTRL_CLOSE is delivered late, behind another client's held handler, gets only what is left of the 5 s.

## Failure classes
- **Containment:** ruled out. `Joined`, `Kill` and `terminate` failures are logged and never use `?`. A refused CONNECT emits no `Joined`; `a_client_joins_before_its_connect_reply_and_only_on_success` covers this. The pid comes from the driver's descriptor, not from the client's payload.
- **Retained memory:** ruled out. There are at most 256 `ClientProcess` handles in `clients` and `doomed` combined, with no payload.
- **Amplification:** bounded. One `GraceExpired` causes at most 256 `TerminateProcess` calls. The engine sleeps up to 3 s, but only after the server is closed.
- **Boundaries:** no byte streams change. The timing boundary is finding 5.
- **Custody:** findings 1 and 3. Pid reuse between CONNECT and open is recorded in §7.3 and the change fragment as a known limitation, so it isn't a finding here.
- **Provenance:** no ported code is added, and `THIRD_PARTY_NOTICES.md` needs no entry.

## Design questions
- §10 has no row for #1259; the closest is the PR-2 row's interim "Drop … kills the child after 2 s". The work is recorded in §7.3, V9, V10 and §11.2, and the shape has the owner's approval. The owner should confirm that is enough for scope.

## Optional improvements
- `kill_at` is measured from the hang-up, not from when the ctrl worker actually delivers CTRL_CLOSE. This is recorded in V9; a comment in `kill()` would help.

## Checks
- `cargo test -p rusty_conhost` (Linux, with `CARGO_TARGET_DIR` in `$TMPDIR` because the default path is read-only): 186 passed, 0 failed. `own_pty.rs` ran 0 tests (Windows-only).
- `cargo clippy -p rusty_conhost --all-targets -- -D warnings` (Linux): clean.
- `python3 .github/scripts/changes.py check`: "562 fragment(s) ok".
- New core tests at base: they use `Effect::Joined`, `Effect::Left` and `Effect::Kill`, which don't exist there, so they can't pass at base. The fixture line `expect kill 7` would fail at base. I reasoned this from the diff rather than running anything at base.

## Validation gaps
- **conhost source:** cloning microsoft/terminal was denied by the network sandbox (github.com, 403). The design's citations (`ProcessHandle.cpp:21`, `_closeEventSent`) and V9's "Windows ends a handler at about 5 s" are unverified.
- **Windows-only code:** no Windows target is installed, so none of this was compiled or linted: `runtime.rs` engine tests, `own_pty.rs`, `rusty_term/src/backend/own.rs`, and `platform-windows` `condrv.rs`.
- **CI:** I didn't see the PR's CI results.
- **Probes that would settle the open points:**
  - A detached-child probe (`FreeConsole` then sleep) for finding 1.
  - The `own_pty.rs:384` test run at base for finding 4.
  - A run checking the exit code Windows itself uses when it ends a held CTRL_CLOSE handler.

## Verdict
**Changes required.**
