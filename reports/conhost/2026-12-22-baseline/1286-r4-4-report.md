<!-- conhost/1286-r4 run 4, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 322 s, 2355701 tokens, $1.84 -->

# Review of PR 1286 (Rusty-Mill/rusty_mill)

All three earlier findings (K1–K3) are fixed at this head. Two new P2 defects remain: a client whose CONNECT lands right at the grace deadline escapes the kill, and the V10 doc row describes a case that can't happen. **Verdict: changes required.**

- **Base:** `2478d63c4b2a52b8a2d4fcd58eb338f40b8feee7`
- **Head reviewed:** `f24f50b38fa97064e8945ca36b6581b020aba820`. I fetched `pull/1286/head` and it matches this SHA, as does the checkout's `HEAD`.

## Earlier findings, re-checked
- **K1 (P1), identity: fixed, but only checked against the source.** `track` (runtime.rs:903) opens the client through its CONNECT thread before the reply goes out. `confirm_join` (runtime.rs:1000) sends that reply on its own and keeps the handle only if the reply is delivered.
  - If the CONNECT thread dies, ConDrv aborts the CONNECT. A delivered reply therefore proves `tid` still named the original thread when the engine opened it.
  - That argument rests on two ConDrv behaviours the author observed on Beast (`tests/condrv.rs`). I could not run them (see validation gaps).
  - `a_client_that_dies_before_its_connect_reply_is_never_held` would fail without the fix.
- **K2 (P2), reaper threads: fixed.** At most `MAX_WORKERS = 8` worker threads run. The queue grows only with the number of panes closed. A worker finds the queue empty and retires under one lock (commit ad760968). Tests cover a burst and the retire race.
- **K3 (P2), inline fallback outside the join: fixed.** If no thread can start, the job stays queued and counted in `in_flight`, and `join` runs it. Only a job submitted after `join` runs inline, which the code comments and §4.5 document. rusty_term drops every handle before the backend on both the TUI path (`run_async` parameter drop order) and the GUI path (`app` drops before `backend`).

## Blocking findings

**F1 (P2): a client whose CONNECT is read in the last turn before the grace deadline is never ended**
- **Where:** `crates/libs/ui/rusty_conhost/src/runtime.rs:923` (`Engine::kill`), with :683 and :969–977.
- **Trigger:** a CONNECT that completes in the wait which ends at the 2 s deadline.
- **Trace (from the source):**
  1. `serve` handles the CONNECT. `Joined` sets `self.joining = Some((pid, …))` and `Reply` sets `self.reply`. The turn ends.
  2. The next `work()` sees `grace.expire(now)` and runs `GraceExpired`. The core emits `Kill{pid}` for every pid in `console.clients` (console.rs:754), and `connect` has already added this pid there.
  3. `Engine::kill` does `self.clients.remove(&pid)` and finds nothing, because the pid is still in `joining`. Nothing is marked for killing.
  4. `CloseServer` then calls `teardown`, and `confirm_join` puts the pid into `self.clients`. Nothing reads that map again.
  5. The client gets CTRL_CLOSE (released from `after_reply`) but never `terminate`. A `ping -t`-like client that ignores the closed console's errors keeps running: the S1 case this PR exists to fix.
- **Docs this makes false:** the change fragment's "every client still attached at the 2 s grace deadline is now terminated" and the V10 row's "a late client is also ended".
- **Fix:** in `kill`, if `self.joining` holds `pid`, mark it as doomed-on-join. On a successful `confirm_join`, push it to `doomed` instead of `clients`, and set `kill_at` the same way `kill` does.
- **Regression test:** a Windows engine test in `runtime.rs`, e.g. `a_client_joining_as_the_grace_expires_is_ended`. It turns the engine until `reply` and `joining` are set, calls `handle(Event::HangUp)`, arms the grace already expired (`arm_grace(Instant::now() - GRACE)`), calls `work()`, and asserts that `doomed` contains the pid. It fails at this head.

**F2 (P2): V10 describes a late client that cannot exist**
- **Where:** `docs/projects/term/conhost/design.md:483`.
- **The claim:** "one connecting at 4.9 s gets about 0.1 s".
- **Why it can't happen (from the source):** `arm_grace` sets `grace` (now + 2 s) and `close_started` at the same instant, and the server closes when the grace expires. No CONNECT can be read after about 2 s, so a late client always gets at least about 3 s before the 5 s kill. (After F1 is fixed, a client at about 2 s is ended too.)
- **Fix:** reword the row, e.g. "one connecting just before the 2 s close gets about 3 s". No test needed; it's a doc fix.

## Design questions
- Ending lingering clients at 5 s is recorded in V9/V10 and was approved by Nano. Closing a pane or exiting rusty_term now waits up to about 5 s whenever a `start /b` grandchild is still attached. That is intended, and I don't consider it a defect.

## Optional improvements
- `jobs_accepted_during_join_are_waited_for` joins every closer thread before it calls `reaper.join()`, so it never runs anything while `join` is in progress. Its name and comment overstate what it covers.
- `confirm_join` now logs a `complete_io` error (including `BrokenPipe`) where the old code propagated it with `?`. The next `submit_read` still reports a dead server, so nothing is lost, but a comment saying so would help.

## Checks run
| Check | Result |
|---|---|
| `cargo test -p rusty_conhost` (Linux, scratch target dir) | 186 passed, 0 failed. Includes the 4 new or changed core tests and `synthetic-backpressure.txt` with `expect kill 7`. `own_pty`: 0 tests on Linux |
| `cargo test -p rusty_term --lib` | 131 passed, 2 ignored. The 7 reaper tests pass |
| `cargo clippy -p rusty_conhost -p rusty_term --all-targets -D warnings` | clean (Linux cfg) |
| `cargo clippy -p platform-windows --all-targets -D warnings` | clean, but the Windows-only code isn't compiled on Linux |
| `python3 .github/scripts/changes.py check` | 562 fragments ok |
| New tests run at base | not run. Every new test uses `Effect::Joined`/`Kill`/`Left`, `reaper.rs` or `ClientProcess`, none of which exist at base, so they can't compile or pass there. The fixture's new `expect kill 7` line has no matching effect at base |

## Validation gaps
- **Windows-only code:** I can't compile or run it (no Windows target installed). That covers the `runtime.rs` engine tests, `own.rs` tests, `own_pty.rs` (`…ended_by_the_kill_bound`, `grandchildren_still_attached…`) and the `platform-windows/tests/condrv.rs` probes. K1's soundness depends on two of those probes:
  - `a_connect_whose_client_died_unread_is_not_delivered`
  - `a_connect_reply_to_a_client_that_died_after_the_read_fails`

  A D4 Windows run log for these is needed.
- **conhost source:** the sandbox denied GitHub access, so I couldn't clone microsoft/terminal at `09beddc6`. That leaves unverified:
  - the design's citation `IoDispatchers.cpp:431` (that `Descriptor.Object` is the CONNECT thread id);
  - that conhost under ConPTY never terminates a client itself (the V9 premise).

  CONNECT and DISCONNECT replies are unchanged in this diff, so no API reply parity is affected. I found no conhost test covering lifetime kills; none would be expected, since conhost doesn't do this.
- **Approval gate:** the D2 admission for `OpenThread`, `GetProcessIdOfThread` and `THREAD_QUERY_LIMITED_INFORMATION` still needs Dottius's co-sign (design §11.2, "pending"). That's a merge prerequisite, not a code defect.

## Failure classes
- **Containment:** a failed `track` or `confirm_join` is only logged and never bubbles up with `?`. A failed `terminate` is logged. A CONNECT whose output size is too small never joins (core test).
- **Retained memory:** one `ClientProcess` per pid (bounded by §6.1), one `joining` slot, and `doomed` no larger than the client set. Reaper jobs grow only with panes closed. No cap is broken.
- **Amplification:** not applicable. No input or output path changed.
- **Boundaries:** the only timing boundary is the grace deadline, where F1 is.
- **Custody:** the child moves into the reaper job and is killed by `end_survivor` if it outlives the shutdown. The server is closed by `teardown` before `reap`. The engine thread outlives every `OwnPtyMaster` until `set_shut_down`. Exits that skip Drop: none found in rusty_term's Windows paths (`process::exit` comes only after `runtime::run` has dropped the backend).

## Verdict
**Changes required** (F1, F2).
