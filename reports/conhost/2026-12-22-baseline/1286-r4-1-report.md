<!-- conhost/1286-r4 run 1, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 369 s, 3056582 tokens, $2.05 -->

I re-checked all three prior findings at this head: K1, K2 and K3 are fixed. I found three new defects, so the verdict is **changes required**. One of them is P1.

**Pin:** Rusty-Mill/rusty_mux PR 1286. Base `2478d63c4b2a52b8a2d4fcd58eb338f40b8feee7`, head `f24f50b38fa97064e8945ca36b6581b020aba820`. `git fetch origin pull/1286/head` gave FETCH_HEAD = HEAD = f24f50b3, and the base is an ancestor. The diff covers 14 commits and 18 files.

## Prior findings

- **K1 (P1): the identity check proved only the current (pid, tid) pair. Fixed, as far as the code goes.** The engine now opens and checks the client before the CONNECT reply goes out (`track`). It sends that reply on its own rather than with the next read, and keeps the client handle only if the reply is delivered (`confirm_join`, `runtime.rs:1000`, called from `work` at 724 and `teardown` at about 971).
  - I checked that the held handle always belongs to the CONNECT reply being sent. Nothing produces a second reply between the CONNECT and its delivery: the `READ_INPUT` failure path, the dead-console path and the panic path all leave the open never started or already discarded.
  - The argument holds if ConDrv fails the reply once the client's thread is gone. A delivered reply then means that thread was alive when the host opened it. ConDrv's behaviour here is author-reported from a Windows machine ("Beast"); see gaps.
- **K2 (P2): one reaper thread per closing handle, with no bound. Fixed.** There are now at most 8 workers (`reaper.rs:24`), and extra closes queue. `a_burst_runs_on_at_most_max_workers_and_join_waits_for_all` passes.
- **K3 (P2): an inline fallback job escaped the shutdown join. Fixed.** If no thread can start, the job stays queued and counted, and `join` runs it. *Executed:* I put back the old inline, uncounted path in a scratch copy, and `a_job_with_no_thread_waits_for_join_and_never_blocks_the_close` failed 3 of 3 runs.
  - The only remaining inline path runs after `joined`. Neither front end reaches it:
    - **TUI:** `run_async`'s `reader` drops before `backend`, since parameters drop in reverse order.
    - **GUI:** panes live in `WindowState` inside `gui::run`, and the backend drops when `main` returns.

## Blocking findings

**F1 (P1): a client whose CONNECT is served in the last engine turn before the deadline is never ended.**
- **Where:** `runtime.rs:683` (`work` handles `GraceExpired` first), `runtime.rs:923-924` (`kill`) and `runtime.rs:724`.
- **Trigger:** a CONNECT that arrives within one engine turn of the 2 s deadline.
- **Trace (source-traced):**
  1. In turn N, `serve` handles the CONNECT. The console adds the client and emits `Joined`, then `Reply`. The engine sets `joining = Some((p, ...))` and holds the reply in `self.reply`, not yet sent.
  2. Turn N+1's `work()` checks `grace.expire(now)` before anything else. The console emits `Kill{p}`, because `p` is already in `Console::clients` (`console.rs:754`).
  3. `Engine::kill` looks `p` up in `self.clients`, doesn't find it (it is still in `joining`), and returns. Then `CloseServer` triggers `teardown`, which calls `confirm_join` and adds `p` to `self.clients`.
  4. Nothing is doomed, so `reap` ends nobody. The client still gets CTRL_CLOSE, released after the reply, but it is never ended.
- **Impact:** the S1 failure this PR fixes comes back for that client. A late `start /b ping -t` outlives the console. This contradicts the fragment ("every client still attached at the 2 s grace deadline is now terminated") and V10 ("a late client is also ended 5 s after the first CTRL_CLOSE").
- **Fix:** send any held CONNECT reply and confirm it before handling `GraceExpired`. Alternatively, have `kill` recognise a pending `joining` pid so that `confirm_join` dooms it (setting `kill_at`) instead of only holding it.
- **Regression test (Windows engine test in `runtime.rs`):** turn until `engine.reply.is_some() && engine.joining.is_some()`, set the grace already expired, call `engine.work()`, then assert `engine.doomed` holds the pid. After `reap`, assert the child exits with `0xC000013A`. This goes red at head.

**F2 (P2): design §7.3 says "Nothing waits on that thread."**
- **Where:** `design.md:589`.
- **Problem:** §11.2's `wait_shut_down` (line 943), the §4.5 Drop row (line 359), and `OwnBackend`'s reaper and join all wait for exactly that thread to set the shutdown latch. The doc disagrees with the code.
- **Fix:** say that `OwnPtyMaster::wait_shut_down` waits on it.

**F3 (P2): the retire-race regression test doesn't guard its fix.**
- **Where:** `reaper.rs:284`, `jobs_queued_as_workers_retire_run_without_join` (from ad7609685).
- **Executed** in a scratch crate holding only `reaper.rs`:
  - With the exact pre-fix worker from 970d3b01 (`self.drain(); self.lock().workers -= 1;`), the test passed 10 of 10 runs.
  - It failed only when I widened the race to a 2 ms sleep, and then only 2 of 5 runs.
- **Fix:** make the test deterministic. For example, add an injectable hook between "queue found empty" and retiring, like `with_spawn`, then queue a job while all 8 workers are paused there. Assert it runs without `join`.

## Design questions

- None that hurt a real client beyond what V9 and V10 record.
- The new Win32 admission (`OpenThread`, `THREAD_QUERY_LIMITED_INFORMATION`, `GetProcessIdOfThread`) still lacks Dottius's co-sign, per `design.md:588/900`. It isn't listed in §11.1, which says unlisted changes need approval on the PR. That is a decision for the owner, not a defect.
- §10 has no row for #1259. Rows 8 (lifetime) and 10 (reserved for issues found at the milestone) are the nearest fit, so I'm not calling it scope drift.

## Optional improvements

- `Shared::set_shut_down` is skipped in two places: the `Starter::start` "engine thread gone" path, and any engine-thread panic outside the console's catch. `wait_shut_down` then runs its full 6 s, and the child is killed only as the fallback. Both are practically unreachable. Setting the latch from a drop guard in the engine closure would make "returns once the console has closed" hold on every path.

## Checks performed

| Check | Result |
|---|---|
| `python3 .github/scripts/changes.py check` | pass (562 fragments ok) |
| `cargo test -p rusty_conhost` (Linux, `CARGO_TARGET_DIR=$TMPDIR/target`) | pass: 186/186 lib tests, including the new console tests and the fixture with `expect kill 7`. own_pty ran 0 tests (Windows-only) |
| `cargo test -p rusty_term --lib reaper` | pass, 7/7 |
| `cargo clippy -p rusty_conhost -p rusty_term --all-targets -- -D warnings` (Linux) | clean |
| Reaper mutation probes (scratch crate) | K3 test catches its mutation; F3 test does not (above) |

The new tests can't compile at the base: `Effect::Joined`, `Effect::Kill`, `KILL_AFTER` and `reaper.rs` don't exist there. So they are red at base by construction; I didn't run them there.

## Validation gaps

- **Windows-only code wasn't compiled, linted or run.** No Windows target is installed. That covers `runtime.rs` engine tests, `own_pty.rs`, `own.rs`, platform-windows `condrv`, and the three new `tests/condrv.rs` probes.
- **K1 depends on unconfirmed ConDrv behaviour.** The proof needs ConDrv to drop an unread CONNECT, and to fail a reply sent after the client died. To settle it, run `a_connect_whose_client_died_unread_is_not_delivered` and `a_connect_reply_to_a_client_that_died_after_the_read_fails` on Windows, and record the result in the D4 log.
- **Conhost parity citations are missing.** The sandbox blocked `github.com` (403), so I couldn't clone microsoft/terminal at `09beddc6`. Two claims are unverified:
  - The design's `IoDispatchers.cpp:431` citation, that conhost reads the descriptor's `Object` field as the CONNECT thread id.
  - That conhost never ends a client itself. V9 records this.
- **Required CI** (`required-gate`, Windows jobs): I didn't see its results.

## Verdict

**Changes required.** F1 (P1), F2 (P2) and F3 (P2) block.
