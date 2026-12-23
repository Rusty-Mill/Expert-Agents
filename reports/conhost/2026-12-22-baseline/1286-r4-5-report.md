<!-- conhost/1286-r4 run 5, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 254 s, 1918190 tokens, $1.49 -->

I re-checked K1–K3 at f24f50b3. All three are fixed, but I found one new defect, so the verdict is **changes required**.

**Repository:** Rusty-Mill/rusty_mill · **PR:** 1286 · **Base:** `2478d63c4b2a52b8a2d4fcd58eb338f40b8feee7` · **Reviewed head:** `f24f50b38fa97064e8945ca36b6581b020aba820` (the fetched `pull/1286/head` matches it).

## Prior findings at this head

- **K1 (P1, thread-id check proved only the current pid/thread pair): resolved.** The engine now opens and checks the client while its CONNECT is still unanswered (`runtime.rs` `track`). It sends that reply on its own and keeps the client only if the send succeeds (`confirm_join`, `runtime.rs:999-1012`). A failed send just drops the client: it isn't routed through `?`, so the console stays up. The reasoning holds as long as ConDrv cancels a CONNECT whose thread has died; the evidence for that is a Windows-only test reported by the author (gap 2 below).
- **K2 (P2, one reaper thread per closing handle with no limit): resolved.** `reaper.rs` caps workers at `MAX_WORKERS = 8` and queues the rest. Since ad760968, a worker sees the empty queue and retires under the same lock, so no queued job is left waiting for `join`. Two tests cover this: `a_burst_runs_on_at_most_max_workers…` and `jobs_queued_as_workers_retire_run_without_join` (50 rounds of 9 jobs).
- **K3 (P2, inline fallback job escaped the join barrier): resolved.** When no thread can start, the job stays queued and counted, and `join` runs whatever is left before waiting for the count to reach zero. Jobs run inline only after `join`. I traced that this can't happen in rusty_term:
  - **TUI:** `run_async` drops `reader` (the second parameter) before `backend`.
  - **GUI:** `App` and its panes (`Pane.writer` is the original handle) are locals of `gui::run`, so they drop before `main` drops the backend.

## Blocking findings

### F1 (P2): a client whose CONNECT is answered in the turn the grace runs out is never ended
- **Where:** `crates/libs/ui/rusty_conhost/src/runtime.rs:717-727` (`work`: `GraceExpired` is handled before the held reply is sent), `:909-916` (`kill`), `:970-976` (`teardown`).
- **Trigger, source-traced:**
  1. A turn's `wait` returns a CONNECT just before the 2 s deadline.
  2. `serve` passes it to the core, which adds the pid to `Console.clients`. The engine sets `joining = Some((pid, h))` and holds the reply.
  3. The next `work()` starts at or after the deadline. `grace.expire(now)` fires first, and `Console::close` emits `[Kill{pid}…, CloseServer, Eof]`.
  4. `Engine::kill(pid)` calls `self.clients.remove(&pid)` and gets `None`, because the handle is still in `joining`. Nothing is doomed.
  5. `CloseServer` runs `teardown`, which calls `confirm_join`. That delivers the reply and *then* puts the handle into `clients`, after the kill pass has already run.
- **Result:** the client gets its console, then CTRL_CLOSE (released after the reply), but is never terminated.
- **What it contradicts:** V10 ("a late client is also ended 5 s after the first CTRL_CLOSE"), §7.3 ("Kill{pid} for every process still attached"), and the change fragment ("every client still attached at the 2 s grace deadline is now terminated").
- **Impact:** the client this PR is meant to end, for example a `ping -t`-like grandchild that a CTRL_CLOSE handler starts, keeps running after its console has closed. That is the #1259 failure.
- **Parity:** not a parity issue. conhost never ends clients; the oracle here is the design's V9/V10.
- **Required correction:** in `Engine::kill`, if `self.joining` holds this pid, mark it doomed (for example a `doom_joining` flag), and have `confirm_join` push to `doomed` instead of `clients` on success. Alternatively, send the held CONNECT reply before handling `GraceExpired` in `work()`.
- **Regression test** (Windows engine test in `runtime.rs`, next to `a_joined_client_is_held_from_its_connect_and_ended_by_kill`):
  1. Run `turn()` until `engine.reply.is_some()`.
  2. Call `engine.arm_grace(Instant::now() - GRACE - Duration::from_millis(1))`, then `engine.work()`.
  3. Assert that `engine.doomed` contains `pid`. Then set `kill_at = Some(now)`, call `reap()`, and assert the exit code is `0xC000013A`.
  - This test goes red at the head.

## Design questions
None.

## Optional improvements
- §7.3 says "Nothing waits on that thread" about the sleep in `reap`, but `wait_shut_down` (§11.2.2) and rusty_term's reaper both wait for it. Rewording it as "nothing joins that thread" would avoid the contradiction.

## Other failure classes
- **Containment:** a failed CONNECT reply is only logged, and a failed `open` fails closed and is logged once. The pid and thread id come from the ConDrv descriptor, which the driver fills in and the client can't forge.
- **Retained memory:** `clients` and `doomed` hold at most one handle per pid, within the §6.1 client limit. The reaper queue holds one small boxed closure per closed pane, and each job bounds its own wait (6 s plus 250 ms).
- **Amplification:** none. One CONNECT costs one extra `complete_io` call and three Win32 calls.
- **Boundaries:** the only boundary this diff adds is the grace deadline racing a held reply, which is F1. No byte-split paths changed.
- **Custody:** the direct child is still killed when the host reports done but the child survives (`end_survivor`), or when `wait_shut_down` times out. After an engine error or panic, grandchildren are not ended; §7.3 and the change fragment record this.

## Checks performed
- `python3 .github/scripts/changes.py check`: "562 fragment(s) ok".
- `cargo test -p rusty_conhost` (Linux, scratch target dir): 186 passed, 0 failed. This includes the core tests and the `synthetic-backpressure` fixture with its new `expect kill 7` step. The Windows-only engine tests in `runtime.rs` and `tests/own_pty.rs` don't build on Linux (0 tests ran there).
- `cargo test -p rusty_term --lib reaper`: 7 passed.
- `cargo clippy -p rusty_conhost -p rusty_term --all-targets -- -D warnings` (Linux): clean.
- Against the base: the new tests don't compile there, since `Effect::Joined`, `Kill`, `Left` and `Reaper` don't exist, and the fixture's `expect kill 7` step would fail. I didn't run them at the base.

## Validation gaps
1. **Windows-only tests I couldn't run:** the `runtime.rs` engine tests, the `own.rs` backend tests, and the three new `platform-windows/tests/condrv.rs` probes. The Windows clippy run (which f24f50b3 addresses) is unseen too, as is CI for this head. I only have Linux targets.
2. **The ConDrv behaviour K1's fix depends on** (a dead client's CONNECT is never delivered, and its reply fails with `ERROR_OPERATION_ABORTED`; a thread can't finish exiting while its CONNECT is pending) is the author's Beast report. The probe that would settle it: run `a_connect_reply_to_a_client_that_died_after_the_read_fails` and `a_connect_whose_client_died_unread_is_not_delivered` 20× each on Windows 10 and Windows 11. Add a variant that ends only the CONNECT thread (with `TerminateThread`) rather than the whole process.
3. **conhost source:** I couldn't clone microsoft/terminal; the sandbox proxy refused github.com. The claim that a CONNECT descriptor's `Object` is its thread id (`IoDispatchers.cpp:431`, `ConsoleHandleConnectionRequest`) and that conhost never terminates clients come from the design's citation and my memory of the source. I didn't check them against the pinned commit `09beddc6`.
4. **Approval:** the new D2 admission (`OpenThread`, `GetProcessIdOfThread`) still needs Dottius's co-sign (§11.2). That's a governance step, not a code defect.

## Verdict
**Changes required** (F1).
