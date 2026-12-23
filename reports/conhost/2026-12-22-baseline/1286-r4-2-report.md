<!-- conhost/1286-r4 run 2, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 326 s, 2156252 tokens, $1.62 -->

I found one blocking defect, a P2, so the verdict is **changes required**. All three prior findings (K1–K3) are resolved at this head.

**Repository:** Rusty-Mill/rusty_mill, PR 1286
**Base:** `2478d63c4b2a52b8a2d4fcd58eb338f40b8feee7`
**Head:** `f24f50b38fa97064e8945ca36b6581b020aba820`. I fetched `pull/1286/head` and it matches this SHA. The prior review's commit, 0ce71b34, is an ancestor of the head.

## Prior findings, re-checked at this head

- **K1 (P1), resolved.** The engine opens the client while its CONNECT is unanswered, using the CONNECT's thread id. The thread handle stays open until the process handle is open (`condrv.rs` `ClientProcess::open`). The client is held only after its reply has been delivered on its own (`runtime.rs:720-726`, `confirm_join`, `runtime.rs:1000-1012`). A held reply never rides on the next read request. I checked whether a leftover open-but-unconfirmed client could be held under the next CONNECT: it can't, because `joining` is only set in `track` and is always consumed in `work` or `teardown`. A failed reply drops the client. The proof depends on how ConDrv handles a dead client's CONNECT, and that is author-reported from Windows only (see validation gaps). One more pin: a held handle keeps its process object alive, so a held pid can't be reused. That makes the early return in `track` (`runtime.rs:904`) safe.
- **K2 (P2), resolved.** The reaper caps itself at 8 worker threads (`MAX_WORKERS`, `reaper.rs:24`), and further jobs wait in its queue. A worker retires under the same lock that found the queue empty, and `run` checks the worker count under that lock, so a job can't be stranded. I ran `jobs_queued_as_workers_retire_run_without_join` 30 times with no failures (*executed*).
- **K3 (P2), resolved.** When no thread can start, the job stays queued and counted, and `join` runs it (`reaper.rs:63-82`). The only path that still runs a job on the caller's thread is a handle dropped after `join`, and that is documented (design §4.5 Drop row). Neither front end can reach it:
  - **Terminal UI:** the `reader` parameter is dropped before `backend`. I confirmed that drop order for an `async fn` with a scratch program (*executed*).
  - **GUI:** each pane owns its original handle as `Pane.writer`, inside `app`, a local of `gui::run`. `main` drops the backend only after `gui::run` returns.

## Blocking findings

**F1 (P2): a client whose CONNECT is read in the last turn before the grace deadline is never ended.**
- **Where:** `crates/libs/ui/rusty_conhost/src/runtime.rs:683-685` with `:720` (`work`), `:923-930` (`kill`) and `:970-975` (`teardown`).
- **Trigger:** a CONNECT that arrives just before the 2 s deadline.
- **Failure scenario (*source-traced*):**
  1. In turn N, the wait returns with a CONNECT from pid P. The core emits `Joined{P}` and then the reply. `track` stores P's handle in `joining`, and the reply waits in `self.reply`.
  2. In turn N+1, `work` handles `GraceExpired` (line 683) before it delivers the held reply (line 720). The core emits `Kill{P}`, because P is already in its client list.
  3. `Engine::kill` finds nothing for P in `self.clients`, because P is still in `joining`, so it does nothing.
  4. `CloseServer` then runs `teardown`, whose `confirm_join` inserts P into `self.clients` after the kill pass has finished.
  5. `reap` ends only the clients it moved aside, so P runs on after the console has closed.
- **Docs this makes false:** design §5.10 V10 ("a late client is also ended 5 s after the first CTRL_CLOSE"), §7.3, and the change fragment's "every client still attached at the 2 s grace deadline is now terminated".
- **Real client:** a late `ping -t`-style grandchild (S1), the case V10 exists for.
- **Required correction:** either:
  - deliver the held reply before handling `GraceExpired` in `work`; or
  - make `Engine::kill` also mark a matching `joining` entry, so `confirm_join` moves it aside once delivered.
- **Regression test:** a Windows engine test in `runtime.rs` tests:
  1. Turn the engine until `engine.reply.is_some()` for the child's CONNECT.
  2. Arm the grace in the past, so `grace.expire` fires.
  3. Call `engine.work()`.
  4. Assert that `engine.doomed` contains the child's pid.

  It goes red at this head.

## Design questions
None. Ending clients 5 s after CTRL_CLOSE, including a late client getting only the time left, is recorded in V9 and V10 with Nano's approval.

## Optional improvements
- `a_connect_reply_to_a_client_that_died_after_the_read_fails` prints the error but doesn't check what kind it is. Asserting that it is the abort error would pin the evidence the identity proof rests on.
- §10 has no row for #1259. The work is recorded in §5.8, §7.3, V9, V10 and §11, so I don't count this as scope drift.

## Parity oracle
I couldn't fetch the conhost source: the sandbox refused `github.com:443` (user denied). The following come from memory and are unverified at the pinned commit `09beddc6`:
- **CONNECT's thread id:** conhost's `ConsoleHandleConnectionRequest` in `src/server/IoDispatchers.cpp` (the design cites line 431) treats the descriptor's Process and Object fields as the client's process and thread ids. Its process handle is opened by pid alone, with no thread check.
- **Ending clients:** conhost never terminates a client itself. Under ConPTY the close sends CTRL_CLOSE and Windows ends the handler after about 5 s. Microsoft's `ClosePseudoConsole` docs say attached clients are terminated.
- **conhost's own tests:** I found none for client termination.
- **Clients that depend on it:** cmd, `ping -t` (S1).

## Failure classes
- **Containment:** a bad pid or thread id fails the open, logs once and holds nothing. The descriptor's ids come from ConDrv, not the client. A failed reply isn't treated as an engine error.
- **Retained memory:** at most one handle per pid, bounded by `MAX_CLIENTS` (§6.1). The doomed list is no larger. Queued reaper jobs hold only an `Arc` and a child handle.
- **Amplification:** nothing in the diff expands bytes.
- **Boundaries:** the diff touches no byte stream.
- **Custody:** the child is owned by the reaper job, which kills it if it's still alive (`end_survivor`). If no thread can start, `join` runs the job. The server handle path through `teardown` is unchanged. If the engine thread dies, `wait_shut_down` stops waiting at 6 s and the child is killed. F1 is the one custody gap.

## Checks
- `cargo test -p rusty_conhost` on Linux: 186 passed.
- `cargo test -p rusty_term --lib reaper`: 7 passed; repeated 30 times with no failures.
- `cargo clippy -p rusty_conhost -p rusty_term --all-targets -- -D warnings` on Linux: exit 0.
- `python3 .github/scripts/changes.py check`: 562 fragments ok, exit 0.
- **Guards at base:** the head's fixture `synthetic-backpressure.txt` fails against the base source, missing `kill 7`, so it guards the change. The new core tests use `Effect::Joined`, `Left` and `Kill`, which don't exist at base, so they can't pass there.

## Validation gaps
- All Windows-gated code went uncompiled and unrun here, and only the Linux toolchain is installed. That covers the `runtime.rs` Engine and its new tests, `pty.rs`, `own.rs` and its tests, platform-windows `condrv` and `tests/condrv.rs`, and clippy for Windows. I didn't see CI results for any of it.
- These author-reported Windows results need a Windows run:
  - ConDrv never delivers a dead client's CONNECT: `a_connect_whose_client_died_unread_is_not_delivered`.
  - The reply to a client that died after the read fails: `a_connect_reply_to_a_client_that_died_after_the_read_fails`.
  - A client is opened only through its CONNECT thread: `a_client_is_opened_only_through_its_connect_thread`.
- **ConDrv message ids:** whether the driver can reuse a cancelled CONNECT's id for a new request, which would let a stale reply succeed. A Windows probe could settle it: kill the client after the read, start another, then complete the old id.
- **conhost citations:** unverified at the pinned commit, because the source couldn't be fetched.

## Verdict
**Changes required** (F1).
