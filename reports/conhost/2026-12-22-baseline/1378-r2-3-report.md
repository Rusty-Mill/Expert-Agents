<!-- conhost/1378-r2 run 3, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 252 s, 1223143 tokens, $1.28 -->

I found two defects at this head: a leftover piece of K1, and a missing provenance entry. K2 is fixed. My verdict is **changes required**.

**Pinned review**
- Rusty-Mill/rusty_mill, PR 1378. Base `594a5fe11242eac430538a03a643f862bed5218a`, head `8e315daa34f850e2fe8fa73c95524c9d4f0eb55a`. The fetched `pull/1378/head` matches the head SHA. The prior review's commit 3d537c2c is an ancestor of the head.

**Prior findings at this head**
- **K1 (a resize during a timed-out wait is forgotten): partly fixed.** `cursor_wait_expired` now leaves the cursor `Dirty` when `resized` is set, and `a_resize_during_a_timed_out_wait_asks_again_next_time` fails at 3d537c2c (executed). One path is still open; see F1.
- **K2 (the cursor query is not ordered behind parked output): fixed.** `Screen` now counts every byte it sends (`emitted`), and a CPR is only used if nothing went out after its DSR. Every write to the terminal goes through `Screen::forward` (screen.rs:446–452), which is the only caller of the queue's private `push`, so the count misses nothing. `output_after_the_query_makes_its_cpr_stale` fails at 3d537c2c (executed).

## Blocking findings

**F1 (P2): a resize during the wait is still forgotten if a stale CPR comes in before the timeout.** *Executed.*
- **Where:** `src/console/sync.rs:114-115` (`cursor_reported` → `send_dsr`), `:155-161` (`send_dsr` resets `resized: false`), `:130-134` (`cursor_wait_expired`).
- **Trigger:** resize 1 → GetConsoleScreenBufferInfo sends DSR 1 and is held → resize 2 sets `resized: true` → the CPR for DSR 1 arrives, is stale, and DSR 2 is sent with `resized: false` → no answer to DSR 2 before the 500 ms deadline, which still runs from DSR 1.
- **Result:** the cursor is marked `Clean`. The next GetConsoleScreenBufferInfo is answered at once from the host's cursor (status 0, no DSR sent), so resize 2's drift is never resynced. This contradicts design.md:456: "A resize during that wait leaves the cursor marked, so the next call asks again."
- **Realistic case:** DSR 2 sits behind a full output queue, as in the K2 scenario where a command prints during a resize. PSReadLine then draws on the wrong row until the next resize.
- **Probe:** `probe_resize_then_stale_cpr_then_timeout` in my scratch copy fails on the head.
- **Fix:** keep a "resized during this wait" bit that survives a re-ask and is cleared only when a CPR is actually applied. A timeout with that bit set should leave the cursor `Dirty`.
- **Regression test:** a core `Event` test in `sync.rs`: Resize(6) → SBI held → Resize(3) → Input(`ESC[5;1R`) → `CursorWaitExpired` → the next SBI returns `i32::MIN` and the output ends with `DSR_CPR`.

**F2 (P2): `sync.rs` carries the microsoft/terminal notice but `THIRD_PARTY_NOTICES.md` doesn't list it.** *Source-traced.*
- **Where:** `src/console/sync.rs:20-26` says "see THIRD_PARTY_NOTICES.md" and carries the MIT header, citing `screenInfo.cpp`, `ApiDispatchers.cpp` and `InputStateMachineEngine.cpp`.
- **Problem:** the notices file says "Those files carry the notice below", and `sync.rs`, `screenInfo.cpp` and `CaptureNextCursorPositionReport` are not in its list. The PR doesn't touch the notices file.
- **Fix:** add a bullet for `src/console/sync.rs` with those three sources. If GH#18725 is newer than `09beddc6` (see the gaps below), also update the pinned commit.
- This is a docs fix; no test needed.

## Ruled out (failure classes)
- **Containment:** a short descriptor or a non-output handle is answered at once (`bad_calls_fail_without_waiting`). Only the terminal's `Event::Resize` marks the cursor (`console.rs:840` → `output.rs:320`), so a client can't trigger the 500 ms wait. Under V1, the Set*Size calls don't change the size.
- **Retained memory:** no packets are read during the wait, so `held_info` holds about one packet's fixed part. It counts in `waiting()`, so admission sees it.
- **Amplification:** one CPR completes only the few held calls. A re-ask sends at most one 4-byte DSR per stale CPR, and a stale CPR needs output sent in between. A fake CPR typed during the wait is taken as the answer, the same rule as conhost's "next CPR".
- **Boundaries:** splitting a CPR across input slices goes through the existing `Decoder` pending buffer, which is unchanged. A CPR outside the screen is clamped by `Grid::set_cursor` (grid.rs:1767). An unparseable CPR is passed on as input. If input decoding is paused (`echo_held` / `reads_cut`), the CPR isn't seen and the wait falls back to the 500 ms timeout, so nothing deadlocks.
- **Custody:** no DISCONNECT can be read during the wait. Close clears the held calls (`drop_held_info`), and the server teardown path is unchanged. The runtime clears `cursor_until` once the wait is over.

## Design questions
- The host sends its DSR through `Screen::host`, which first flushes any held client prefix. A client escape sequence split across two writes, with a GetConsoleScreenBufferInfo between them after a resize, would be broken in both the model and the terminal. The same already happens with other host VT. I couldn't check conhost's behaviour here (see the gaps).

## Optional improvements
- `a_resize_while_asking_asks_again` also checks that the deadline is not re-armed. Once F1 is fixed, it could also check what a timeout does after the re-ask.

## Checks run
- `cargo test -p rusty_conhost` at the head (scratch clone): **passed**, exit 0 (295 lib tests and 7 bench-example tests). `tests/own_pty.rs` ran 0 tests on Linux.
- `cargo clippy -p rusty_conhost --all-targets --features fuzz -- -D warnings`: **clean**.
- `python3 .github/scripts/changes.py check`: **613 fragment(s) ok**.
- Head's `sync.rs` tests run against 3d537c2c: the K1, K2 and deadline tests **fail** there, as they should.
- At the base, `sync.rs` doesn't exist, and `v3_the_cursor_resyncs_from_the_terminal_after_a_resize` would fail because the call was answered immediately. That is source-traced; I didn't run it.

## Validation gaps
- **conhost source not checked:** cloning github.com was blocked by the sandbox's network policy. So I have no `path:line` citations for `WaitForConptyCursorPositionToBeSynchronized`, `CaptureNextCursorPositionReport` or the timeout rules. I also couldn't confirm that the pinned `09beddc6` already contains the GH#18725 change. A rerun with github.com allowed would settle both.
- **Windows-only test not run:** `own_pty.rs` `a_client_positioning_from_the_cursor_follows_the_terminal_after_a_resize` needs a Windows run, as does a `conhost_probe mark` run under ConPTY to compare.
- **CI not seen:** I didn't see the PR's CI result, including `required-gate`.

## Verdict
**Changes required** (F1, F2).
