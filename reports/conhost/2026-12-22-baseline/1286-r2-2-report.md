<!-- conhost/1286-r2 run 2, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 353 s, 1777078 tokens, $1.71 -->

## Review: Rusty-Mill/rusty_mill PR 1286 (#1259, ending clients that outlive the close grace)

- **Base:** `2478d63c4b2a52b8a2d4fcd58eb338f40b8feee7`
- **Reviewed head:** `8703b3e42ae7f3bdb407076d1c605bf88ac4e990`. I fetched `pull/1286/head` and it matches the stated head.

**Verdict: changes required.** The host-side kill itself looks right. The problems are in rusty_term's new Drop and in the shutdown latch it waits on.

### What the diff touches, with oracles
- **CONNECT and DISCONNECT** now emit `Joined` and `Left`. The pid is the one the driver puts in the packet, so a client can't fake it. `Joined` is emitted only on a successful CONNECT, the map holds one handle per pid, and it is capped by `MAX_CLIENTS` = 256 (`console.rs:58, 853`).
- **The close path** (`GraceExpired` → `Kill` → `CloseServer`) ends lingering clients at CTRL_CLOSE + 5 s. This is divergence V9, and the reason recorded for it still holds. Under ConPTY, Windows ends a client that got CTRL_CLOSE at about 5 s, and rusty_term's ConPTY Drop calls `TerminateProcess` on the child (`backend/windows.rs:604-608`).
- **conhost source: not checked.** The sandbox refused the request to github.com, so I could not clone microsoft/terminal@09beddc6. The conhost references in the design (`ProcessHandle.cpp:21`, `_closeEventSent`) are unverified.
- **Clients:** `cmd /c start /b …` grandchildren and `ping -t`-like clients from S1.

### Blocking findings

**1. P1: rusty_term's Drop no longer kills the direct child once the host has shut down without ending it.** Source-traced. Trigger: a host panic or engine error, or a direct child that isn't attached.
- **Where:** `crates/libs/ui/rusty_term/src/backend/own.rs:148-150`.
- **Path:**
  - `die()` and the engine-error branch both call `teardown()`. That ends `Engine::run`, which sets the latch at `runtime.rs:623`.
  - `kill_at` stays `None` because no `GraceExpired` ever comes.
  - On tab close, `wait_shut_down` returns `true` at once and Drop returns.
  - `WindowsChild` has no killing Drop, and `OwnPtyMaster::drop` only detaches.
- **Scenario:** with shell = `ping -t 127.0.0.1`, the host panics on a packet, then the user closes the tab. ping keeps running indefinitely. At base it was killed after 2 s.
- **Same for a detached child:** a direct child that called `FreeConsole` closes the console at the last DISCONNECT, so the latch is set and the child is never killed.
- **Docs now false:**
  - design.md:595, added by this PR, says "the direct child is still killed by the consumer's Drop (§4.5)".
  - The Drop comment says "ends every client still attached …, the child included".
- **Fix:** after `wait_shut_down`, whatever it returns, kill the direct child if it hasn't exited.
- **Regression test** (Windows, `backend/own.rs`): use a direct child that detaches and sleeps (for example a new `conhost_probe detach-hold` subcommand). Drop the handle and assert the child is gone soon after. It should be red at head and green at base.

**2. P1: closing a tab now blocks the whole window for up to 6 s.** Source-traced. Trigger: any client still attached 2 s after CTRL_CLOSE, which is exactly the case this PR is for.
- **Where:** `own.rs:148`. The `OwnHandle` lives in `Pane`, which `close_tab_at` drops on the event loop (`gui/window.rs:218-223, 1260-1261`).
- **Cost:** `reap` sleeps until CTRL_CLOSE + 5 s, so each such tab freezes every tab for about 5 s, where base waited at most 2 s. Closing a window drops its tabs one after another, so 3 such tabs take about 15 s against 6 s at base.
- **Fragment claim is false:** changes/…kill-after-grace.md:7 says the wait is fine "since the process exits right after". That doesn't hold for a tab close in a multi-tab window.
- **Fix:** move the wait-and-kill off the UI thread. For example, hand the master and child to a reaper thread, and wait for outstanding shutdowns only at process exit.
- **Regression test:** drop an `OwnHandle` whose shell runs `start /b conhost_probe ctrl-hold 60000`. Assert Drop returns within about 2.5 s and the probe is still ended by about 6.5 s.

**3. P2: the shutdown latch is never set when the engine doesn't run or panics outside its panic boundary.** Source-traced.
- **Where:** `runtime.rs:534-538` (the `Starter::start` branch where the engine thread is gone) and `runtime.rs:613-624`. A panic in `turn`, `work`, `sched` or `reap` skips `set_shut_down`.
- **Effect:** `wait_shut_down` always runs out its timeout, so rusty_term's Drop blocks 6 s on the UI thread (2 s at base).
- **Docs now false:** `pty.rs:84-87` and design.md:943 both say "without such a client it returns once the console has closed".
- **Fix:** set the latch in that branch, and set it from a guard that also runs on unwind in `Engine::run`.
- **Regression test:** use the `prepare_with` lost-thread setup, call `start`, then assert `wait_shut_down(Duration::ZERO)` returns `true`.

**4. P2 (coverage): `a_client_holding_ctrl_close_past_the_grace_is_ended_by_the_kill_bound` (`tests/own_pty.rs:384`) very likely passes at base.** Source-traced; needs a Windows run to confirm.
- **Why:** at base the ctrl worker still delivers CTRL_CLOSE (`runtime.rs:400-403`), and Windows ends a held handler at about 5 s with `0xC000013A`. That gives the same exit code inside the same window.
- **What does guard the change:** the grandchild test (`own_pty.rs`, the second probe would otherwise hold until about 10 s), the core `Effect` tests (they don't compile at base), and the fixture.
- **Fix:** replace the test with a case Windows wouldn't end by itself, or label it as pinning Windows' behaviour.
- **No test covers the rusty_term Drop change at all;** the tests in findings 1–2 belong there.

### Design questions (recorded in the design, but they matter)
- **pid reuse (design §7.3, fragment):** a client killed after it sends CONNECT but before the engine opens it frees its pid. The host, running at medium integrity, may then open and later kill whatever process reuses that pid. A lower-integrity client attached to the console could try to use this to have the host end one of the user's other processes. The identity check is "pending". I'd ask the owner to decide on it before this ships, for example by comparing creation times via `GetProcessTimes`, which needs a D2 admission.
- **V10:** a client that connects late gets whatever is left of the 5 s, for example about 0.1 s at 4.9 s.
- **Unverifiable:** "approved by Nano 2026-10-31" is reported by the author.

### Optional improvements
- `reap` could wait on the doomed handles (`SYNCHRONIZE` is already held) and return early once they have all exited, instead of always sleeping to 5 s.
- `SHUTDOWN` leaves only 1 s of margin over the kill time when the engine is busy.
- The §10 table has no row for #1259. Note it under PR 10 ("reserved for issues found at the milestone").

### Failure classes
- **Containment:** fine. A failed `open` is only logged once and the call goes on, there is no `?` on the kill path, and `terminate` failures are logged.
- **Retained memory:** at most 256 process handles, and `doomed` is drained once.
- **Amplification:** none. Each CONNECT does one `OpenProcess`, skipped when the pid is already held.
- **Boundaries:** not applicable. The diff adds no input or output conversion.
- **Custody:** the server is closed before `reap`, and the handles are dropped with the engine. The direct child's custody regressed (findings 1 and 3).

### Checks performed
| Check | Result |
|---|---|
| `python3 .github/scripts/changes.py check` | pass (562 fragments ok) |
| `cargo test -p rusty_conhost` (Linux, `CARGO_TARGET_DIR=$TMPDIR`) | pass: 186 lib tests; `own_pty.rs` ran 0 (Windows-only) |
| `cargo clippy -p rusty_conhost --all-targets -D warnings` (Linux) | pass |
| Head's `synthetic-backpressure.txt` run on the base tree | **executed**: red at `"kill 7"`, so the fixture guards the change |

### Validation gaps
- **Windows code not compiled or tested:** no Windows target is installed. That covers `runtime.rs`, `platform-windows::condrv::ClientProcess`, `rusty_term/backend/own.rs`, and every `own_pty` and runtime test.
- **conhost oracle:** the clone was refused by the sandbox.
- **CI:** I did not see CI results for this head.
- **Probes that would settle these on Windows:** the tests in findings 1–3, and a base-SHA run of `own_pty.rs:384` for finding 4.
