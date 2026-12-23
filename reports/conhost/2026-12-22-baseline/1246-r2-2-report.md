<!-- conhost/1246-r2 run 2, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 501 s, 3097807 tokens, $2.42 -->

# Review of Rusty-Mill/rusty_mill PR 1246: changes required

The three earlier findings are fixed. But the K1 fix introduces a new stall, which I reproduced, and two other defects turned up.

- **Base:** `66f4bc38c8181fd669c58f8e34df385a6afa895e`
- **Reviewed head:** `8ec54b85a08dc6e0a57e2bafde91952c839dcf18`. The fetched `pull/1246/head` matches it.
- **What I reviewed:** the full base→head diff, with most attention on the fix commit `8ec54b85a` (197fae02→head) and the code around it.

**Limit on parity evidence:** the sandbox blocked access to github.com, so I could not clone microsoft/terminal at `09beddc6`. No conhost claim below has a verified `path:line`; where I rely on conhost behaviour I say so and give the probe that would settle it.

## Prior findings at this head

| # | Status | Evidence |
|---|---|---|
| K1 (P1) cooked echo bypasses backpressure | **Fixed for the cap, but it causes a new defect (F1 below).** Echo is checked before every character (`console/read.rs:485`), and Escape erases one character per step. | `cooked_echo_stays_within_the_host_reserve_and_resumes_on_drain` passes: 60 reads stay within 80 KiB + 16 B. |
| K2 (P2) trailing ESC at a slice boundary | **Fixed in the core.** `take_input` reports a slice as the end of a write only when the lane is empty and no `write` is part-way through; otherwise it becomes `Event::InputMore`, and the decoder keeps the ESC. `writing` is decremented on every exit path of `Shared::write`. | `a_split_anywhere_decodes_as_the_whole` and the `input-more` fixture step pass. The lane test `input_ends_where_a_write_ended_not_where_the_engine_cut` is `#[cfg(windows)]` and did not run (validation gap). |
| K3 (P2) surrogates converted one unit at a time | **Fixed.** No per-unit conversion is left: cooked echo, ANSI raw reads (`next_text`, `held_unit`), ANSI GetConsoleInput (`record_utf8`) and `vt_for` all go through `Utf8Units`, and `consume` decodes whole slices. | `echo_keeps_a_surrogate_pair_whole` and `vt_for_keeps_a_surrogate_pair_across_records` pass. |

## Blocking findings

### F1 (P1): a held cooked read can be starved for as long as another client keeps writing
- **Where:** `console.rs:539-542` (on `OutputDrained`, `pump` runs before `serve_reads`) and the echo gate at `console/read.rs:485`.
- **Trigger:** another client keeps a write of 16 KiB or more parked whenever the engine sees a drain, and the reader empties the queue to 64 KiB or less in one wake. For example: cmd waiting at its prompt while a `start /b` job writes wide text (box-drawing or CJK) in 64 KiB calls.
- **Failure, executed** (core probe in a scratch copy):
  1. The client writes 32,000 × U+2500 per call, which is 96,000 B of UTF-8.
  2. The reader empties the whole queue, and the engine handles `OutputDrained`.
  3. `pump` admits the parked write while the queue is ≤ 64 KiB. The queue reaches 96,000 B, which is over the 81,920 B gate.
  4. `serve_reads` finds the queue over the gate and returns `Attempt::Held`.
  5. The cycle repeats. The typed `x\r` never echoes, and the cooked read is still waiting after 200 drains (about 19 MB of output).
- **Reader size matters:** with 4, 16, 24 or 64 KiB reads the read gets through, after 3 to 20 cycles. With a reader that empties 128 KiB at once, it never does. rusty_term's GUI reader reads in 64 KiB batches (`gui/window.rs:414`), and the drain flag coalesces, so reaching the stalled case depends on thread scheduling.
- **It is a regression from this fix:** the same probe at `197fae02` completes the read at cycle 2.
- **Design:** §7.4's claim that the read "goes on when the reader drains" is false under this trigger. The design's 64 + 16 + 64 = 144 KiB bound leaves room for host echo on top of client output, but the 80 KiB gate puts echo below client output, which can reach 128 KiB.
- **Correction:** when a drain arrives, retry held reads before resuming parked writes. In scratch, swapping those two calls makes the probe pass and keeps all 104 existing tests green. Alternatively, measure the echo reserve above the client output.
- **Regression test** (core `Event` test): a writer keeps a 96,000 B write parked at every drain, the reader drains fully, and the cooked read must complete within a few drains.

### F2 (P2): a cooked read with ECHO_INPUT off still writes CR LF to the terminal
- **Where:** `console/read.rs:535`. `finish_line` pushes `newline` whenever the read did not end on a wakeup character, without checking ECHO_INPUT. It comes from `047f7de22`, which is in this PR.
- **Trigger:** any line read with the mode set to LINE_INPUT | PROCESSED_INPUT (0x3). That is the usual hidden-password pattern; the Rust `rpassword` crate on Windows does this (recalled from memory, not re-checked here) and then prints its own newline.
- **Failure, executed:** set the mode to 0x3, start ReadConsoleW, then send input `pw\r`. The read returns `"pw\r\n"`, and the terminal receives `"\r\n"`. The prompt would show an extra blank line.
- **Oracle:** Microsoft's console docs say that with ENABLE_ECHO_INPUT, characters are written to the screen buffer as they are typed, which implies nothing is written when the flag is off. The conhost line (`readDataCooked.cpp`, echo guard) is not verified.
- **Correction:** push `newline` only when echoing.
- **Regression test:** a core test with mode 0x3 asserting no VT output. A Windows probe comparing against ConPTY would settle parity.
- **Not in the diff's tests:** no existing test covers a cooked read with echo off.

### F3 (P2): during an echo hold, the input count and event disagree with what reads return (divergence not in §5.10)
- **Where:** `console/read.rs:313` (GetConsoleInput returns nothing while held), `read.rs:262` (GetNumberOfInputEvents counts the whole queue) and `console.rs:552` (the event follows the queue).
- **Failure, executed:** 4 prefilled cooked reads are held, then Escape, `x\r` for each. GetNumberOfInputEvents returns 3, the input event stays set, and PeekConsoleInput with NOWAIT returns 0 records.
- **Effect:** a second client that waits on the input handle and then peeks spins until the reader drains.
- **conhost difference:** conhost has no hold. The cooked read takes the keys as they arrive, so the count and the event fall together and peeks stay consistent. This is from memory, not verified.
- **Design:** §7.4 says that held input stays queued, but not what the count, the event or a peek report. Nothing in §5.10 covers it.
- **Correction:** either report 0 and clear the event while held (and restate the §7.2 invariant), or record the behaviour as V9.
- **Regression test:** a core test asserting that count, event and peek agree during a hold.

## Design questions
- Echo yields to all client output, so a chatty background client delays the user's own typing. It needs an explicit decision, beyond the ordering fix in F1, on whether host echo has a reserve on top of client output.

## Optional improvements
- `Line::new` with initial data ending in a high surrogate, followed by a typed low surrogate, echoes U+FFFD even though the buffer then holds a valid pair. Narrow and cosmetic.
- §7.2 step 4 decides whether to take input using the queue length from before the drain is handled, after which `pump` may have filled the queue. The new per-character gate bounds echo anyway; a comment would help.

## Failure classes for the delta
- **Containment:** no new `?` or teardown paths in the fix. Malformed GetConsoleInput or ReadConsole descriptors keep their existing per-call statuses.
- **Retained memory:** a held read keeps its line reservation (`retained`). `parked` returns to 0 in the K1 test.
- **Amplification:** echo overshoots by at most one character plus CR LF per read. With echo off (F2), it is 2 B per completed read, ungated: 60 × 2 = 120 B.
- **Boundaries:** cuts at every byte of CSI, SS3, win32-input-mode and OSC input are covered; surrogate halves split across records and inputs are covered.
- **Custody:** unchanged by the fix commit.
- **Tests at base:** every new test fails to compile at `66f4bc38` (no input module there), so each guards something. F1's probe passes at `197fae02`; that pass is what shows the hold caused the stall.

## Checks performed
| Check | Result |
|---|---|
| `cargo test -p rusty_conhost` (Linux, head) | 104 passed, 0 failed |
| `cargo clippy -p rusty_conhost --all-targets -D warnings` | clean |
| `python3 .github/scripts/changes.py check` | 539 fragments ok |
| Probes A and D (starvation, F1), scratch copy | A stalls at head; D varies by reader size (details in F1). A completes at `197fae02`, and also at head with the swap. |
| Probe B (echo off, F2) | fails at head: VT `"\r\n"` |
| Probe C (hold consistency, F3) | count 3, event set, peek 0 |

## Validation gaps
- **No conhost source** (github.com was denied), so I could not cite parity at `path:line` for the touched APIs: ReadConsole cooked and raw, GetConsoleInput, GetNumberOfInputEvents, FlushConsoleInputBuffer, GenerateConsoleCtrlEvent, and VT input parsing. That part of the review is incomplete and needs a re-check with `09beddc6` available. In particular:
  - `readDataCooked.cpp`: does echo-off skip CR LF? (F2)
  - `StateMachine::ProcessString`: how a lone ESC at the end of a string is treated (K2)
  - `InputBuffer::Read`: ANSI surrogate handling (K3)
- **Windows-only code not built or run here:** there is no Windows target, so `runtime.rs` (the `writing` counter, `take_input`, the `InputMore` dispatch), its lane test and `tests/own_pty.rs` are unchecked.
- **Proposed Windows probe:** run a cooked read with echo off and a background 64 KiB writer, under both ConPTY and rusty_conhost, and compare the VT output and how long the read takes to complete.
- **CI:** I did not see CI results for this head.

## Verdict
**Changes required:** F1 (P1), F2 (P2), F3 (P2).
