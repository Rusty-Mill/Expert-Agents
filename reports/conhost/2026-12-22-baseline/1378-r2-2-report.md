<!-- conhost/1378-r2 run 2, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 453 s, 3168460 tokens, $2.28 -->

# Review: Rusty-Mill/rusty_mill PR 1378

**Verdict: changes required.** I found three P2 defects: a missing provenance entry, design docs that no longer match the code, and no test for the runtime's timeout. Both prior findings, K1 and K2, are fixed at this head.

The parity half of the review is incomplete. The sandbox refused github.com, so I couldn't clone microsoft/terminal, and none of the ConPTY behaviour the PR claims has a conhost source citation from me. Even with these three fixed, the PR can't get "no blocking findings" until that part is checked.

- **PR:** 1378
- **Base:** `594a5fe11242eac430538a03a643f862bed5218a`
- **Reviewed head:** `8e315daa34f850e2fe8fa73c95524c9d4f0eb55a`. The fetched `pull/1378/head` matches it.

## Prior findings at this head
- **K1 (a resize during a timed-out wait is forgotten): fixed.** In `sync.rs:414-424` a timeout now leaves the cursor marked as possibly wrong when a resize came during the wait. *Executed:* I ran the head's sync tests against the code at 3d537c2c. `a_resize_during_a_timed_out_wait_asks_again_next_time` fails there ("the newer resize is not forgotten") and passes at head.
- **K2 (the cursor query isn't ordered behind parked output): fixed.** `Screen::forward` (`screen.rs:451`) now counts every byte sent to the terminal. I checked that it is the only caller of `OutputQueue::push`; the startup and closing sequences are only sent outside a wait. A CPR is applied only if nothing went out after its DSR (`sync.rs:402`). *Executed:* `output_after_the_query_makes_its_cpr_stale` fails at 3d537c2c ("X went out after that DSR") and passes at head. `a_resize_while_asking_asks_again` also fails there ("the first deadline holds"), which matches the single-deadline change.

## Blocking findings

**F1 (P2, provenance): `sync.rs` isn't listed in THIRD_PARTY_NOTICES.md**
- **Where:** `crates/libs/ui/rusty_conhost/src/console/sync.rs:308-314` and `THIRD_PARTY_NOTICES.md:9-42`.
- **Trace (source-traced):** `sync.rs` says it follows microsoft/terminal's `screenInfo.cpp` `WaitForConptyCursorPositionToBeSynchronized`, `ApiDispatchers.cpp` and `InputStateMachineEngine.cpp` `CaptureNextCursorPositionReport`. It carries the Microsoft MIT header and says "see THIRD_PARTY_NOTICES.md". The notice lists the files that carry that header, and `sync.rs` isn't one of them; neither is `screenInfo.cpp` among the sources.
  - `cells.rs` and `codepage.rs` are also missing, but that predates this PR.
- **Fix:** add a `src/console/sync.rs` entry naming those three sources.
- **Regression check:** none exists. A check that every file with the Microsoft header appears in the notice would fail on this, and on the two older gaps.

**F2 (P2, design doc disagrees with the code): §7.2 and §7.4 don't cover the new store, gate or deadline**
- **Where:** `docs/projects/term/conhost/design.md:551,556,561,638,656`.
- **Trace (source-traced):**
  - §7.4:656 says "Any store a later PR adds names its cap in one of these tables in the same PR." The new `held_info` queue (`console.rs:80`) isn't named anywhere. In practice it holds at most one entry of at most 92 bytes (`WRITE_BACK_CAP`), because nothing new is taken during a wait.
  - §7.4:638 says "Waiting calls (reads and parked writes together)", but `waiting()` now also counts held screen-buffer-info calls (`console.rs:802`).
  - §7.2:551 and 556 describe a single deadline that is "armed once, and no wake or event moves it". The runtime now has a second deadline, `cursor_until` (`runtime.rs:684-688, 721-724, 992`), which is re-armed on every wait.
  - §7.2:561's admission step doesn't mention that packets are refused while a CPR is awaited.
- **Fix:** add a row for held calls and their cap, reword the waiting-calls row, and add the cursor deadline and the admission gate to the §7.2 loop.
- **Regression check:** documentation only.

**F3 (P2, missing test): nothing tests the runtime's cursor-wait timeout**
- **Where:** `runtime.rs:684-688, 721-724, 992`.
- **Trace (source-traced):** if arming the deadline on `Effect::AwaitCursor` broke, `cursor_until` would stay empty. The runtime would then take no new packets until a CPR arrived (`sched.rs:904`). With a terminal that is attached but never answers DSR 6, every client of that console would hang.
  - No Linux test reaches this path: the deadline lives in `runtime.rs`, not in `sched`.
  - The fuzz harness models its own deadline (`fuzz.rs:739-787`).
  - The only Windows test, `own_pty.rs`, uses a terminal that does answer.
  - No step file under `tests/fixtures/` uses `await-cursor` or `cursor-wait-expired`.
- **Fix and test:** either move the deadline into `sched`, alongside `Grace`, and add a fake-clock test asserting `CursorWaitExpired` fires on the first turn at or after 500 ms, or add an `own_pty.rs` test whose terminal ignores DSR 6. That test should assert that a GetConsoleScreenBufferInfo after a resize completes within about 500 ms plus slack and that the next call isn't held.

## Failure classes checked
- **Containment: holds.** A short descriptor (under 92 bytes) or a bad handle is answered at once without asking (`sync.rs:360-366`; test `bad_calls_fail_without_waiting`). A refused completion is only logged (`runtime.rs:1062`). A CPR outside the screen is clamped by `Grid::set_cursor` (`grid.rs:1767`). Clients can't trigger a resize themselves (V1, and `resize` returns early when the size is unchanged).
- **Retained memory: holds.** At most one held call of at most 92 bytes, which counts toward the 64-call limit.
- **Amplification: holds.** One CPR causes at most one 4-byte DSR and answers at most one held call. Repeated asks are bounded by the single 500 ms deadline.
- **Boundaries: holds.** `take_input` reports end-of-input only when the input lane is empty and no write is in progress, or at a write that itself ends in ESC (`runtime.rs:331-347`). A CPR written in one go can't be split after ESC, and a cut at the 16 KiB slice keeps the partial sequence pending. A CPR is pure ASCII, so UTF-8 and surrogate splits don't apply.
- **Custody: holds.** A held call's id goes into `pending`, so a panic still answers it (`runtime.rs:957, 1071`). Closing drops held calls and clears the wait (test `closing_drops_the_held_calls`).
- **Mistaking a client's CPR for the host's: ruled out.** The host answers a client's own DSR 6 from its model and strips it (§5.6), so the terminal only ever answers the host's DSR. rusty_term reports the cursor as an absolute screen position even under origin mode (`grid.rs:1938`), which is how the host applies it.

## Design questions
- **A client's own DSR 6 after a resize** is still answered from the host's model before any resync (§5.6, V11). A VT client such as edit.exe that uses DSR 6 instead of screen buffer info would get the old row. Whether conhost under ConPTY also waits for the resync there is unverified.

## Optional improvements
- PR 4's §10 row could get an "As built (#1375)" note, as other follow-ups have.

## Checks run
- `cargo test -p rusty_conhost` at head on Linux: passed, 295 + 7 tests, including all 11 sync tests and the fuzz run. The default target dir was read-only, so I set `CARGO_TARGET_DIR` to `$TMPDIR`.
- `cargo clippy -p rusty_conhost --all-targets -- -D warnings`: passed on Linux. The Windows-only code in `runtime.rs` and `own_pty.rs` isn't compiled there.
- `python3 .github/scripts/changes.py check`: 613 fragments ok.
- Old-code runs in scratch copies outside the reviewed tree:
  - The head's sync tests against the code at 3d537c2c: 3 fail, as described above.
  - The head's `v3_the_cursor_resyncs_from_the_terminal_after_a_resize` at base: fails ("held for the CPR"), so it guards the change.

## Validation gaps
- **No conhost source.** None of the ConPTY claims (GH#18725, the 500 ms wait, the cited functions) is confirmed. These probes, run under real ConPTY, would settle the open questions:
  - **When the DSR goes out.** After a resize, is `ESC[6n` sent straight away (eager) or only at the next GetConsoleScreenBufferInfo (lazy, as this PR does)? Capture the pseudoconsole's output after a resize with no client call.
  - **Which APIs wait.** Do GetConsoleScreenBufferInfoEx's siblings, ReadConsoleOutput or a client's own DSR 6 also wait for the resync?
  - **Late CPRs.** A CPR that arrives after the 500 ms timeout is now possible: row 1 decodes as a Ctrl/Shift+F3 key, and with VT input on it reaches the client as raw text. Does conhost behave the same way?
- **Windows-only items not run:** `own_pty.rs::a_client_positioning_from_the_cursor_follows_the_terminal_after_a_resize`, the `mark` probe, the Windows build and clippy, and the D4 run. I didn't see CI results for this head.
