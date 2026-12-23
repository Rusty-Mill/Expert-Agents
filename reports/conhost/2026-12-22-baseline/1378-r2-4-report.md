<!-- conhost/1378-r2 run 4, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 331 s, 2056276 tokens, $1.58 -->

# Review of Rusty-Mill/rusty_mux PR 1378 (the cursor resync after a resize, #1375)

The two earlier findings are fixed and each has a test that guards it. Two documentation defects remain, so the verdict is **changes required**.

- **Repository:** Rusty-Mill/rusty_mill, PR 1378
- **Base:** `594a5fe11242eac430538a03a643f862bed5218a`
- **Head:** `8e315daa34f850e2fe8fa73c95524c9d4f0eb55a`. I fetched `pull/1378/head` and it matches.

## Prior findings at this head

**K1 (a resize during a timed-out cursor wait is forgotten): fixed.**
- At the head, `cursor_wait_expired` (`sync.rs:126-136`) sets the state to Dirty when a resize came during the wait. `answer_held_info` no longer resets it.
- I ran `a_resize_during_a_timed_out_wait_asks_again_next_time` in scratch copies. It fails at 3d537c2c (`sync.rs:308`, "the newer resize is not forgotten", status 0). It passes at the head.
- It also fails at 6e43a7e5, the commit that claimed this fix. That commit set Dirty, but `answer_held_info` then reset the state to Clean, so the fix only takes effect at 8e315daa. Only the head matters for the verdict, but don't treat 6e43a7e5 as a green point.

**K2 (the cursor query is not ordered behind parked output): fixed.**
- `Screen::emitted` counts every byte sent to the terminal. `out.push` is called only from `Screen::forward`, `screen.rs:450`, so every output path is counted.
- A CPR whose DSR had output after it sends DSR 6 again (`sync.rs:114`). One deadline still bounds the wait.
- `output_after_the_query_makes_its_cpr_stale` fails at 6e43a7e5 (`sync.rs:337`) and passes at the head.

## Blocking findings

**F1 (P2): the notices file doesn't list the new conhost-derived file.**
- **Where:** `crates/libs/ui/rusty_conhost/THIRD_PARTY_NOTICES.md:9-39` and `src/console/sync.rs:20-26`.
- **Trigger:** always.
- **Trace (source-traced):**
  - `sync.rs` says its behaviour follows microsoft/terminal: `screenInfo.cpp` `WaitForConptyCursorPositionToBeSynchronized`, `ApiDispatchers.cpp` and `InputStateMachineEngine.cpp` `CaptureNextCursorPositionReport`.
  - It carries the Microsoft MIT header and says "see THIRD_PARTY_NOTICES.md".
  - That file's list of ported files ("Those files carry the notice below at their top") has no entry for `src/console/sync.rs`. The PR doesn't change the file, and searching it for `sync.rs` finds nothing.
- **Fix:** add a `src/console/sync.rs` bullet naming the three conhost sources. If GH#18725 is newer than the pinned commit `09beddc6`, say which commit the port follows. This is a provenance gap, so there is no regression test; reviewing the notices is the check.

**F2 (P2): a design sentence this PR makes false.**
- **Where:** `docs/projects/term/conhost/design.md:494`, the V11 row.
- **Trigger:** always (the text is wrong); in behaviour, only when a key arrives as legacy VT during a wait.
- **Trace (source-traced):**
  - V11 justifies answering client CPR queries from the Grid partly because "a CPR never has to be told apart from a modified F3 key on input".
  - This PR now does exactly that. During a wait, `read.rs:136-142` takes the first `CSI r;c R` as the host's answer.
  - So a legacy-VT Ctrl+F3 (`ESC[1;5R`) that arrives before the real CPR would move the host's cursor to (4, 0) and end the wait. In my probe, the real CPR that follows (row > 1) is then dropped by the decoder.
  - In rusty_term this is unlikely, because the host keeps win32-input-mode on, so keys don't arrive as `CSI R`. The sentence is still false.
- **Fix:** reword V11's reason to say the ambiguity now exists only during the post-resize wait, where §5.7 accepts it as conhost does (`design.md:430`). There is no test for wording. If you want behaviour coverage, add a core test: during a wait, `ESC[1;5R` is taken as the answer, and outside one it is a Ctrl+F3 record (`a_cpr_nobody_asked_for_is_still_input` covers only the outside case).

## Design questions

**Late CPR after a timeout.** The DSR re-send means that under steady output (parked writes draining) there is nearly always a DSR waiting for its answer when the 500 ms timeout fires. Its CPR then arrives as input.
- I probed this in a scratch copy (executed): the probe feeds `ESC[5;3R` after `CursorWaitExpired` and gets 0 records, because the decoder drops `CSI R` with a row above 1.
- So the late answer leaks as a modified F3 key only when the terminal's cursor is on row 1.
- This is recorded behaviour ("A CPR outside a wait is input, as before", §5.7) and not a defect.

## Optional improvements

- The runtime's handling of the deadline (`cursor_until`, `earliest`) has no test. A `sched`-level test that the deadline joins the wait would cover it.
- In `work()`, `CursorWaitExpired` is handled before the turn's input. When a CPR and the deadline land in the same turn, the timeout wins and the CPR becomes input. Handling input first would avoid this narrow race.

## Coverage of the failure classes

- **Containment:** a short descriptor or a bad handle answers at once (`bad_calls_fail_without_waiting`). No new `?` paths were added.
- **Retained memory:** at most one call is held in the runtime, because no packet is taken while waiting. It is counted in `waiting()`, and its `fixed` buffer is capped at `WRITE_BACK_CAP` (`console.rs:1149`), within `MAX_RETAINED_PER_CALL`.
- **Amplification:** a client can't trigger a wait; only a resize can. Each re-send is a 4-byte DSR per CPR received, bounded by the one 500 ms deadline.
- **Boundaries:** CPR values are clamped by `Grid::set_cursor`. Values too large for u16 fail to parse and fall back to input. A CPR split across slices goes through the existing decoder buffering, which this PR doesn't change.
- **Custody:** closing clears the held calls (`drop_held_info`). The fuzz driver asserts no `AwaitCursor` comes after `CloseServer`.

## Checks

| Check | Result |
|---|---|
| `cargo test -p rusty_conhost` at the head | pass: 295, 0, 7 and 0 tests across the test targets, 0 failed |
| `cargo clippy -p rusty_conhost --all-targets -D warnings` | pass |
| `cargo fmt -p rusty_conhost --check` | pass |
| `python3 .github/scripts/changes.py check` | "613 fragment(s) ok" |
| K1 test at 3d537c2c / 6e43a7e5 / head | fail / fail / pass |
| K2 test at 6e43a7e5 / head | fail / pass |
| Late-CPR probe (scratch copy) | late CPR with row > 1 produces 0 records |

The new tests can't run at the base: `sync.rs` and the new events don't exist there.

## Validation gaps

- **conhost source:** cloning microsoft/terminal was blocked by the sandbox (github.com refused, 403). So I couldn't confirm against the source these points:
  - the 500 ms timeout;
  - `WaitForConptyCursorPositionToBeSynchronized`'s generation handling, which K1 relies on;
  - whether GH#18725 exists at the pinned commit `09beddc6`.

  Re-run that check with GitHub reachable.
- **Windows-only tests not run:** `own_pty.rs` `a_client_positioning_from_the_cursor_follows_the_terminal_after_a_resize` and the `conhost_probe` `mark` probe. A D4 Windows run with PSReadLine in `rusty_term --gui` (shrink, grow, type) would settle the real-client behaviour.
- I didn't see CI results for this head.

**Verdict: changes required** (F1 and F2, both P2).
