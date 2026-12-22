<!-- conhost/1286-r3 run 1, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 342 s, 1752848 tokens, $1.61 -->

I ran the base copy with only the head's fixture file swapped in, and `expect kill 7` fails there, so the new fixture step does guard the change. I have enough for the review now.

# Review: Rusty-Mill/rusty_mill PR 1286

- **Base:** `2478d63c4b2a52b8a2d4fcd58eb338f40b8feee7`
- **Reviewed head:** `0ce71b34538a70c4fe5a334d2adb787dbe9b30b6`. I fetched `pull/1286/head` and it matches this SHA.
- **Commits:** 8, from `9753daecd` to `0ce71b345`.

**Verdict: changes required.** Both earlier findings are fixed. Three P2 documentation and scope defects remain. They are listed below with one design question.

## Prior findings at this head

**K1 (P1), CONNECT client identity: resolved, with one remaining risk recorded as a design question below.**
- `Joined{pid, tid}` now carries the CONNECT descriptor's `object` field (`console.rs:776-780`).
- `ClientProcess::open` (`platform-windows/src/condrv.rs:281-293`) does three things in order:
  1. opens the thread with `OpenThread(THREAD_QUERY_LIMITED_INFORMATION)`;
  2. checks that `GetProcessIdOfThread` equals `pid`;
  3. only then opens the process.
- An open thread handle keeps its process object alive, so the pid can't be freed between the check and the open.
- If the open fails, the client is never tracked and never killed (`runtime.rs` `track`).
- The core stores the same `p.process as u32` value (`console.rs` `connect`), so `Kill{pid}` and `clients` agree.
- The guarding test is `tests/condrv.rs::a_client_is_opened_only_through_its_connect_thread`. It asserts that an unrelated live pid is refused with `InvalidInput` and keeps running. It is Windows-only and I could not run it.

**K2 (P2), direct-child fallback skipped: resolved.**
- `end_survivor` (`own.rs:198-209`) now kills the shell whenever it is still running. If the host reports done, the shell first gets 250 ms to exit on its own; if the host timed out, the wait is zero.
- The guarding test is `own.rs::a_child_alive_after_the_host_is_done_is_killed`. It would fail if `done` skipped the kill. It is Windows-only and I could not run it.

## Blocking findings

**F1 (P2): two doc comments still describe the behaviour K2 removed.**
- **Where:** `crates/libs/ui/rusty_term/src/backend/own.rs:172-173` ("Only a host that fails to shut down in time leaves the child to be killed") and `docs/projects/term/conhost/design.md:359`, the §4.5 Drop row ("Only if the host hasn't shut down by then is the direct child killed").
- **Trace (source-traced):** in `end_survivor(child, done = true)`, a child still running after `SETTLE` (250 ms) gets `kill_single`. That is the case after an engine error or panic, or when the host's end of it failed. So the child is killed even when the host shut down in time, which is exactly what the K2 fix does.
- **Fix:** state that the child is killed whenever it is still running once the host is done (after 250 ms) or has timed out.
- **Test:** the behaviour is already guarded by `a_child_alive_after_the_host_is_done_is_killed`. This is a text change only.

**F2 (P2): the §11.2 `wait_shut_down` contract claims more than the code does.**
- **Where:** `design.md:943` says the call blocks "until the console has closed and every client still attached at its close has been ended".
- **Trace (source-traced):** in `Engine::run` (`runtime.rs:613-623`), after `turn()` returns `Err`, or after the panic path closes the console, `kill_at` is `None`. `reap` then returns at once and `set_shut_down` sets the latch with nobody ended. A client the host couldn't open is never ended either.
- The method's own doc (`pty.rs:82-91`) and §7.3 (`design.md:595`) both say this. The §11.2 contract row, the one consumers read, still makes the stronger claim, and it is that claim that produced K2.
- **Fix:** copy the doc's caveat into the row: `true` means the host is done, not that every client exited.
- **Test:** none needed; this is a doc fix.

**F3 (P2): the #1259 work has no §10 entry.**
- **Where:** `design.md:763` (row 8, Lifetime) and `design.md:765` (row 10, reserved) are both unchanged.
- **Trace (source-traced):** the PR changes §7.3's lifetime contract. The host now ends clients, it gains public API in platform-windows, rusty_conhost and rusty_term, and it adds a D2 admission. None of that appears in any §10 row's scope or "As built" note.
- **Fix:** add an "As built (#1259)" note to row 8 or row 10.

## Design question

**Can both ids be reused by one new process?** §7.3 (`design.md:588`) and the change fragment's "Known limitations" record this as the remaining gap. Recorded behaviour isn't a defect under the review rules, but the reason it's treated as rare may not hold.

My reasoning comes from how Windows allocates ids, not from a run:
- Pids and tids come from the same id table, which is commonly described as reusing freed ids most-recent-first.
- When a single-threaded client C (pid P, thread T) dies, T is freed first, then P.
- The next `CreateProcess` on the system could then get pid P for the new process and T for its first thread.
- If so, the double reuse is the normal outcome whenever a process is created inside the window between C's death and the engine serving its CONNECT. It would not be a coincidence.

If ConDrv also sends no DISCONNECT for a connection whose CONNECT never completed, the engine keeps the new process's handle. At any later close deadline it would then terminate that unrelated process, which could mean data loss.

A possible stronger proof: keep the handle only if the CONNECT reply completes successfully. A successful reply means C's request was still pending, so C's thread was alive after the open. That only works if completing a reply for a cancelled request fails, which needs a probe on Windows.

**Probe to settle it:** stall the engine before it serves a CONNECT, terminate the client, and immediately spawn a suspended process. Then record:
- the new process's pid and first tid against the CONNECT's `process` and `object`;
- whether a DISCONNECT arrives for the dead client;
- whether completing its CONNECT reply fails.

## Optional improvements

- §11.1 lists D2 admissions in exact form per PR, but the new `OpenThread`, `GetProcessIdOfThread` and `THREAD_QUERY_LIMITED_INFORMATION` admission appears only in prose in §11.2 (`design.md:900`). A row in §11.1 would match the section's own rule.
- `Reaper::run` drops finished `JoinHandle`s through `retain`, so a job that panicked earlier is never reported at `join`. This only affects diagnostics.

## Failure classes

- **Containment:** `track`, `kill` and `reap` never use `?`. A failed open is logged once per console, and a failed terminate is logged too. Pid and tid come from the driver, not from the client's packet.
- **Retained memory:** at most one process handle per pid, capped by `MAX_CLIENTS`, in `clients` and in `doomed`. Reaper threads are one per closed pane and live at most about 6.25 s.
- **Amplification:** one `GraceExpired` produces at most `MAX_CLIENTS` `Kill`s, and each `terminate` returns without waiting.
- **Boundaries:** ruled out. The diff adds or changes no byte, UTF-8, UTF-16 or slice handling.
- **Custody:**
  - The child moves into the reaper job. It runs inline if the reaper was already joined or no thread can start.
  - The server is taken in `teardown` before `reap` runs.
  - If the engine dies outside `catch_unwind`, the latch is never set, so `wait_shut_down` times out after 6 s and the child is killed.
  - Both front ends drop the handle before the backend, so the reaper is joined before exit. In the TUI, `reader` is dropped before `backend` in `run_async`, then `process::exit` runs. In the GUI, `gui::run` returns and `backend` drops at the end of `main`.

## Checks

| Check | Result |
|---|---|
| `python3 .github/scripts/changes.py check` | printed "562 fragment(s) ok" (I didn't capture its exit code) |
| `cargo test -p rusty_conhost` (Linux) | 186 passed |
| `cargo test -p rusty_term --lib reaper` (Linux) | 4 passed |
| `cargo clippy -p rusty_conhost -p rusty_term --all-targets -D warnings` (Linux target only) | clean |
| Head `synthetic-backpressure.txt` run against base code | fails at `kill 7`, so the fixture step does guard the change |

## Validation gaps

- **Windows-only code is unrun and unlinted.** I couldn't run or lint any of it. Only the Linux target is installed, so all of `runtime.rs`'s engine tests, `own_pty.rs`, platform-windows `tests/condrv.rs`, and the `own.rs` tests (K1 and K2 included) are unverified.
- **No CI results seen.** I didn't see CI results for this head.
- **Conhost source not checked.** The sandbox denied github.com, so I couldn't clone microsoft/terminal at `09beddc6`. Two claims rest on the design's own citation and my memory:
  - CONNECT's `Descriptor.Object` is the thread id (`IoDispatchers.cpp:431`).
  - conhost opens each client's process but never ends it.
- **Admission sign-off not seen.** The design says the D2 admission is "pending Nano's and Dottius's co-sign". I couldn't see the PR comments to confirm the co-sign.
- **The id-reuse probe** from the design question needs a Windows run.
