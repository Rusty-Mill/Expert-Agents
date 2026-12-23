<!-- conhost/1286-r3 run 4, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 212 s, 1324272 tokens, $1.19 -->

K1 is fixed and K2's code is fixed, but I found one new P2: two docs still describe the behaviour K2 removed. That's a defect, so the verdict is **changes required**. Windows-only checks remain unverified (listed below).

**Repository:** Rusty-Mill/rusty_mill, PR #1286
**Base:** `2478d63c4b2a52b8a2d4fcd58eb338f40b8feee7`
**Head:** `0ce71b34538a70c4fe5a334d2adb787dbe9b30b6`. I fetched `pull/1286/head`, and `FETCH_HEAD` equals this SHA.

## Prior findings at this head

**K1 (P1), a client held without proof it is the CONNECT client: fixed.**
- `console.rs:775-780` now sends `Joined{pid, tid}` before the CONNECT reply, with `tid = p.object`.
- `ClientProcess::open` (`platform-windows/src/condrv.rs:281-293`) opens that thread first and requires `GetProcessIdOfThread(tid) == pid` (otherwise `InvalidInput`). Only then, while the thread handle keeps the process alive, does it call `OpenProcess(pid)`.
- If the open fails, the client is not tracked (`runtime.rs` `track`), so `Kill{pid}` finds nothing to end (`kill`).
- `track` returns early when the pid is already held. That is safe because the held handle stops the pid being reused.
- What's left is one new process reusing both the pid and the tid. The change fragment and design §7.3 record this as a known limitation.
- The platform test `a_client_is_opened_only_through_its_connect_thread` covers the mismatch path (a live unrelated pid with the real tid is refused). The same call at 8703b3e4 would have opened the unrelated process, so the test goes red without the fix.
- Source-traced only. I could not re-read conhost: GitHub was denied through the sandbox proxy. The design's claim that conhost reads the thread id from `Descriptor.Object` (`IoDispatchers.cpp:431`, `ConsoleHandleConnectionRequest`) matches my recollection of conhost, but I did not check it at `09beddc6`.

**K2 (P2), the direct-child fallback skipped when the latch is set without a kill: fixed in code.**
- `shut_down` (`rusty_term/src/backend/own.rs`) now always calls `end_survivor(child, done)`. When `done`, it waits 250 ms (`SETTLE`), then kills the shell if it still runs.
- This holds on every path that sets the latch: after an engine error, `run` → `teardown` → `reap` (nothing doomed) → `set_shut_down`, so the shell is still killed.
- The test `a_child_alive_after_the_host_is_done_is_killed` goes red if `end_survivor` returns early when `done`.
- The docs were not updated to match; see F1.

## Blocking findings

**F1 (P2): two docs still say the shell is killed only if the host fails to shut down in time.**
- **Where:**
  - `docs/projects/term/conhost/design.md:359` (§4.5, the Drop row): "Only if the host hasn't shut down by then is the direct child killed".
  - `crates/libs/ui/rusty_term/src/backend/own.rs:172-173` (the `OwnHandle::drop` doc comment): "Only a host that fails to shut down in time leaves the child to be killed."
- **Trigger:** the engine fails (or a host end fails) during the close. The latch is set, `wait_shut_down` returns `true`, and the shell is still running.
- **Failure scenario (source-traced):** `end_survivor(&mut child, true)` waits 250 ms, then calls `kill_single`. The shell is killed even though the host *did* shut down, which is the opposite of what both texts say.
  - These two texts are the very rule K2 removed, and they now also contradict this PR's own §7.3 bullet ("the direct child is still killed by the consumer's Drop"), its change fragment and the `wait_shut_down` doc.
- **Required correction:** reword both to say that once the host is done, or the 6 s wait runs out, a shell still running is killed, after a 250 ms settle when the host is done.
- **Test:** docs only. The behaviour is already guarded by `a_child_alive_after_the_host_is_done_is_killed`.

## Break-it classes (new code: per-client handles, doomed list, latch, reaper)
- **Containment:** pid and tid come from the driver's descriptor, not from the client's payload. A failed open is logged and the call goes on; there is no `?` on the engine path. `Joined` is sent only for a successful CONNECT (`a_client_joins_before_its_connect_reply_and_only_on_success`).
- **Retained memory:** one handle per pid, capped by `MAX_CLIENTS = 256` (`console.rs:58`). Handles are released on `Left`, and `doomed` is drained in `reap`.
- **Amplification:** one `GraceExpired` sends at most 256 `Kill` effects, each a non-blocking `TerminateProcess`. No output is produced.
- **Boundaries:** not applicable; no byte stream, encoding or slice changed.
- **Custody:**
  - Doomed handles survive an engine error after `GraceExpired`, because `run` still calls `reap`.
  - A panic before the grace ends nobody; this is recorded in §7.3.
  - The shell is owned by the reaper job, which kills it if it survives.
  - The GUI path drops `app` (the panes) inside `gui::run`, then the boxed `OwnBackend` in `main`, which joins the reaper.

## Design questions and gates (not findings)
- **D2 admission:** `OpenThread`, `THREAD_QUERY_LIMITED_INFORMATION` and `GetProcessIdOfThread` are a new D2 admission. The design says it is "pending Nano's and Dottius's co-sign" and outside the co-signed §11.1 scope. This is a merge gate for the owner.
- **No §10 row:** there is no §10 row for #1259. The work is an issue follow-up recorded in §7.3, V9 and V10, so I'm not treating it as scope drift.

## Optional improvements
- **Engine test:** `a_client_not_reached_through_its_connect_thread_is_never_ended` uses a tid that doesn't exist (`u32::MAX - 3`). That tests the "thread gone" path, not the "thread is another process's" path its doc comment and the commit message describe. A real thread of an unrelated process, as in the platform test, would cover that path at the engine layer too.

## Checks
| Check | Result |
|---|---|
| `cargo test -p rusty_conhost` (Linux, scratch target dir) | pass: 186 lib tests, including fixtures |
| `cargo test -p rusty_term reaper` | pass: 4/4 |
| `cargo clippy -p rusty_conhost -p rusty_term --all-targets -D warnings` | clean on Linux only; Windows code not compiled |
| `python3 .github/scripts/changes.py check` | pass: 562 fragments ok |
| New tests at base | not run. They use `Effect::Joined`, `Effect::Kill` and `ClientProcess::open(pid, tid)`, which don't exist at base, so they can't compile there. |

## Validation gaps
- **Windows-only tests I could not run** (no Windows host, and only the Linux Rust target is installed):
  - platform-windows `a_client_is_opened_only_through_its_connect_thread`;
  - the runtime engine tests for `Joined`, `Kill` and `Left`;
  - own_pty `a_client_holding_ctrl_close_past_the_grace_is_ended_by_the_kill_bound` and `grandchildren_still_attached_are_ended_together_at_the_kill_bound`;
  - rusty_term `a_dropped_handle_leaves_the_shutdown_to_the_backend` and `a_child_alive_after_the_host_is_done_is_killed`.
- **CI:** I did not see a CI result for this head.
- **conhost source:** not reachable here (github.com was denied by the sandbox proxy). The `Descriptor.Object` = thread id claim rests on the design's citation. The platform test settles it on Windows: it asserts the CONNECT's pid, then opens and ends the client through `connect.object`.

**Verdict: changes required** (F1, P2).
