<!-- conhost/1286-r4 run 3, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 262 s, 1482681 tokens, $1.43 -->

I found two defects in PR 1286, so the verdict is **changes required**. All three prior findings (K1–K3) are fixed at this head.

**Pinned:** Rusty-Mill/rusty_mux PR 1286, base `2478d63c4b2a52b8a2d4fcd58eb338f40b8feee7`, head `f24f50b38fa97064e8945ca36b6581b020aba820`. `git fetch origin pull/1286/head` gives FETCH_HEAD = head SHA, so the pin holds. The checkout has a `.claude/settings.json` change I didn't make; it is not part of the PR and I left it alone.

## Prior findings at this head

- **K1 (P1), fixed.** The host now opens the CONNECT thread, checks it belongs to the client's pid, and then opens the process (`ClientProcess::open`, `platform-windows/src/condrv.rs`). It only keeps that handle once the CONNECT reply is delivered (`confirm_join`, `runtime.rs` ~994). This holds because a thread can't finish exiting while its CONNECT is pending, and ConDrv rejects a reply to a dead client. So a delivered reply proves the thread was the client's own when it was opened. The argument rests on Windows behaviour the author reported; three new `tests/condrv.rs` tests cover it, and I couldn't run them (see gaps).
- **K2 (P2), fixed.** The reaper runs at most 8 threads (`MAX_WORKERS = 8`); extra closes wait in a queue. `a_burst_runs_on_at_most_max_workers_and_join_waits_for_all` covers it.
- **K3 (P2), fixed.** If no thread can start, the job stays queued and counted, and `join` runs it. A job that arrives after `join` still runs on the caller's thread outside the barrier, but rusty_term never reaches that:
  - **TUI:** `run_async` drops `reader` (the second parameter) before `backend`.
  - **GUI:** the panes live in `app` inside `gui::run`, which is dropped before `main` drops the backend.

## Blocking findings

### F1 (P2): a client whose CONNECT reply is still pending at the grace deadline is never ended
- **Where:** `crates/libs/ui/rusty_conhost/src/runtime.rs`. `Engine::work` handles `GraceExpired` (~line 683) before it delivers the held reply (~720). `Engine::kill` (~922) only looks in `self.clients`. `teardown` (~970) then moves the client into `clients` after the kills have already been decided.
- **Trace (source-traced):**
  1. During the grace, a client's CONNECT is read in the last turn before the deadline. The packet and the deadline can end the same `wait`, which reports both.
  2. `serve` applies `Joined`: the client is opened and parked in `self.joining`. `Reply` goes into `self.reply`.
  3. Next turn, `work()` sees the grace expired first. The core's close (`console.rs` ~753) emits `Kill{pid}` for every client, this one included.
  4. `kill()` finds nothing in `clients`, so it does nothing.
  5. `CloseServer` runs `teardown`, where `confirm_join` delivers the reply and inserts the client into `clients`. That map is dropped and `doomed` never gets it.
- **Result:** the client gets its CTRL_CLOSE (released after the reply) but is never terminated. A long-running late client (`ping -t`-like) outlives the console, which is the bug #1259 fixes.
- **Docs it falsifies:** design §5.10 V10 ("Since #1259 a late client is also ended 5 s after the first CTRL_CLOSE") and the change fragment ("every client still attached at the 2 s grace deadline is now terminated").
- **Required correction:** either deliver and confirm a pending CONNECT reply before handling `GraceExpired`, or have `kill(pid)` also match `self.joining` and send a confirmed join to `doomed`.
- **Regression test (Windows engine test in `runtime.rs` tests):** spawn via `engine_on`, turn until `engine.reply.is_some() && engine.joining.is_some()`, arm the grace in the past, call `engine.work()`, and assert `doomed` holds the pid. After `kill_at = now; reap()`, the child should exit with `0xC000013A`.

### F2 (P2): the docs say when the direct child is killed, and the code does otherwise
- **Where:** design §4.5 Drop row (`design.md:359`): "Only if the host hasn't shut down by then is the direct child killed". `OwnHandle::drop`'s doc comment (`own.rs` ~172) says the same: "Only a host that fails to shut down in time leaves the child to be killed."
- **Trace (source-traced):** after an engine error, `Engine::run` calls `teardown`. `kill_at` is `None`, so `reap` returns at once, and `set_shut_down` fires. `wait_shut_down` returns `true`, and `end_survivor(done = true)` kills a still-running child after the 250 ms `SETTLE`. So a host that *did* shut down still has its child killed.
- **Contradiction:** that is the intended behaviour, stated in the code, in `end_survivor`'s doc, in the new §7.3 bullet ("the direct child is still killed by the consumer's Drop") and in the fragment's known limitations. The §4.5 row and the Drop comment contradict it.
- **Required correction:** reword both to "if the child is still running once the host is done (after `SETTLE`) or the wait times out, it is killed".
- **Test:** `a_child_alive_after_the_host_is_done_is_killed` already pins the code; this is a docs-only fix.

## Failure classes
- **Containment:** ruled out.
  - `pid` and `tid` are filled in by the driver, not the client.
  - A failed `ClientProcess::open` is only logged.
  - A failed `confirm_join` only drops the handle, with no `?`.
  - `Joined` is emitted only for a successful CONNECT (`a_client_joins_before_its_connect_reply_and_only_on_success`).
- **Retained memory:** ruled out. Process handles (`clients`, `doomed`) are one per pid, capped by the §6.1 client limit. The reaper queue holds one small job per closed pane, and each job bounds its own wait at 6.25 s.
- **Amplification:** ruled out. One `GraceExpired` ends at most one process per attached pid. The reaper never starts more than 8 threads.
- **Boundaries:** nothing in the diff parses bytes. The one boundary is the timing at the deadline, which is F1.
- **Custody:** ruled out for the server handle, which goes through the existing teardown paths. The direct child moves into the reaper job and is killed if it is still running. A panic inside a job is caught and logged, which would leave the child unkilled. Neither `wait_shut_down` nor `end_survivor` has a panicking path, so this is a note, not a finding.

## Design questions
- V10 as recorded: a late client is ended 5 s after the *first* CTRL_CLOSE, so one that connects at 4.9 s gets about 0.1 s of handler time. This is a recorded decision, not a defect.

## Optional improvements
- `open_failed_logged` logs only the first client that can't be opened; later ones are silent.
- `ReapedPid`'s comment says the job kills on drop "if a test fails"; it relies on kill-on-close, so stating that explicitly would help.

## Checks
| Check | Result |
|---|---|
| `cargo test -p rusty_conhost` (Linux) | 186 passed, 0 failed |
| `cargo test -p rusty_term --lib reaper` (Linux) | 7 passed |
| `cargo clippy -p rusty_conhost -p rusty_term --all-targets -- -D warnings` (Linux) | no code warnings, only existing manifest warnings in other crates |
| `python3 .github/scripts/changes.py check` | 562 fragment(s) ok |

**Run at base:** I didn't run the new tests at base. The new core tests use `Effect::Kill`/`Joined`/`Left`, and `reaper.rs` doesn't exist there, so they can't compile at base. The `expect kill 7` step in the fixture can't pass there either, because base emits no kill.

## Validation gaps
- **Windows tests not run** (I have no Windows): the new engine tests in `runtime.rs`, the `tests/condrv.rs` tests (these are what K1's soundness rests on), the two new `tests/own_pty.rs` tests, the new `own.rs` tests, and Windows clippy.
- **conhost source not reachable.** The request to github.com was refused (403, "user denied"), so I couldn't check the `IoDispatchers.cpp:431` citation that the descriptor's `object` field is the CONNECT thread id. To settle it, give access to microsoft/terminal at `09beddc6`.
- **Aborted CONNECT leaving a phantom client.** When a CONNECT reply fails, the core still records the client. Unverified: does ConDrv later send a DISCONNECT for it? If not, the entry lingers until the grace and blocks `Left{pid}` for a later client that reuses the pid. Probe: extend `a_connect_reply_to_a_client_that_died_after_the_read_fails` to keep reading for 1 s and record any DISCONNECT for that pid.
- **D2 admission pending.** The new `OpenThread`/`GetProcessIdOfThread` admission has Nano's co-sign; Dottius's is still pending per the design doc. CI results for the head were not seen.

## Verdict
**Changes required** (F1, F2).
