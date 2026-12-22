<!-- conhost/1246-r2 run 4, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 366 s, 2326225 tokens, $1.96 -->

# Review of PR 1246 (Rusty-Mill/rusty_mill): verdict **changes required**

All three earlier findings are fixed at this head. The review found two new P2 defects, one design question, and some validation gaps.

- **Base:** `66f4bc38c8181fd669c58f8e34df385a6afa895e`
- **Head:** `8ec54b85a08dc6e0a57e2bafde91952c839dcf18`. `git fetch origin pull/1246/head` gives exactly this SHA, so the review is pinned.
- **Diff:** 18 files, +3,586 / −106. The fix commit for K1–K3 is `8ec54b85` on top of `197fae02`.

## The earlier findings

- **K1 (P1), cooked echo ignored output backpressure: fixed.** `attempt` (`src/console/read.rs:476-512`) now checks `out.len() + echo.len() > ECHO_ABOVE` (80 KiB) before every character. Escape erases one character per step (`cooked.rs` `erase_one`, at most 3 bytes). A cooked read that hits the limit is marked `Held` and keeps its input queued. Reads queued behind it wait (`serve_reads`, `read.rs:433-452`).
  - The read always resumes. A held read means the queue was above 80 KiB. Any later reader `read` therefore starts above `DRAIN_WAKE_ABOVE` (64 KiB), sets `output_drained`, and `Event::OutputDrained` now calls `serve_reads` (`console.rs:539`).
  - Most output this can make is 80 KiB plus about 7 bytes: the last character's echo plus the `\r\n` that `finish_line` adds.
  - `cooked_echo_stays_within_the_host_reserve_and_resumes_on_drain` (60 reads, each holding 24 KiB of erase echo) **fails at 197fae02 and passes at head**. I ran it both ways.
- **K2 (P2), an ESC at a slice boundary was read as the Escape key: fixed.** `Shared::write` now counts writes still in progress (`runtime.rs:142-170`). `take_input` reports a slice as ending a write only when the lane is empty and no write is in progress. Otherwise the engine sends `Event::InputMore`, and `escape(b, false)` keeps the trailing ESC.
  - `a_split_anywhere_decodes_as_the_whole` covers a cut at every byte of CSI, SS3, win32-input-mode, OSC and UTF-8 input, and it passes.
  - The runtime test `input_ends_where_a_write_ended_not_where_the_engine_cut` is Windows-only and I did not run it (see gaps).
- **K3 (P2), surrogate pairs were converted one unit at a time: fixed.** `input::Utf8Units` now handles cooked echo, ANSI raw reads (`next_text` and `held_unit`), ANSI GetConsoleInput (`record_utf8`) and `vt_for`.
  - `ansi_raw_reads_keep_…`, `ansi_records_and_cooked_echo_keep_…` and `a_vt_client_gets_a_win32_surrogate_pair_…` **fail at 197fae02 and pass at head**. So do `a_read_behind_held_echo…` and `a_hang_up_ends_reads_held_back…`.

## Blocking findings

### F1 (P2): the design gives the ANSI record cache as 2 records, but the K3 fix lets it hold 3
- **Where:** `docs/projects/term/conhost/design.md:614` says "one character: 3 bytes, 2 records". The code is `src/console/read.rs:657-671` (`read_records`, `extra = out.split_off(..)`).
- **Trigger:** typing 😀 (U+1F600), then calling `ReadConsoleInputA` with a count of 1.
- **Trace (executed in a scratch probe):** the low half's record now carries the whole 4-byte UTF-8 sequence. The read returns 1 record and keeps 3 (`cached_records.len() == 3`).
  - Before the fix, a lone half became U+FFFD (3 bytes), so 2 was correct. The fix commit changed the cap without updating the §7.4 row.
  - Memory impact is small (60 B instead of 40 B), but §7.4 is normative and now disagrees with the code.
- **Fix:** change the row to "one character: 3 bytes, 3 records" (a 4-byte character keeps at most 3 bytes and 3 records).
- **Test:** add an assertion such as `cached_records.len() <= 3` after a count-1 ANSI read of 😀 to `ansi_records_and_cooked_echo_keep_a_supplementary_character_whole`. It should go red if the bound changes again.

### F2 (P2): while echo is held, PeekConsoleInput answers 0 but GetNumberOfInputEvents answers N, and the design doesn't record this
- **Where:** `src/console/read.rs:313` (`if count == 0 || self.echo_held { Vec::new() }`) and `read.rs:407`.
- **Trigger:** a cooked read is held because more than 80 KiB of output is waiting for the terminal, and any client polls the input.
- **Trace (executed in a scratch probe):** 12 prefilled cooked reads, then Escape and Enter for each in one slice. The result was `echo_held=true`, GetNumberOfInputEvents = 26, `PeekConsoleInput(NOREMOVE|NOWAIT)` = 0, and the input event stays signalled.
  - A client that waits on the input handle and then peeks gets the handle signalled with nothing to read. It spins until the terminal drains.
  - .NET's `Console.KeyAvailable` (`ConsolePal.Windows.cs`) is built on PeekConsoleInput, so it answers false while the count says otherwise. That is a source-traced claim; I couldn't fetch the source to cite lines.
  - conhost has no echo hold, so it never answers this way.
  - §7.4 records only that the cooked read "stops there with its input still queued". It does not say that GetConsoleInput, peek and other reads are blocked, and §5.10 has no entry for it. The design's own §7.2 invariant ("input event signalled iff records are queued") holds, but peek now contradicts it.
- **Fix:** either record this as a §5.10 divergence (and say so in §7.4), or let a NOREMOVE peek see the queue while the hold is on. A peek takes nothing away from the held read.
- **Test:** a core `Event` test: held echo, then assert that a peek's count matches GetNumberOfInputEvents (or, if documented, the recorded answer).

## Design question
- **A paste of more than 4,096 characters into a waiting cooked read loses its beginning.** This is executed: one `Event::Input` of 6,000 × `a` plus CR, with a cooked ReadConsoleW waiting.
  - The read returned 4,096 units. The first 1,906 characters were dropped with `Log(InputDropped)`.
  - Cause: `terminal_input` stores every piece of the slice before `serve_reads` runs, and in plain VT each byte is one record. A 16 KiB slice therefore overflows the 4,096-record cap even though a reader is waiting.
  - The design decides this: §6.1 and §7.4 drop the oldest record, and §7.2 step 4 takes 16 KiB per turn. So it is not a defect.
  - It hurts cmd and pwsh when a terminal pastes without win32-input-mode. With win32-input-mode, a 16 KiB slice is about 1,000 records and stays under the cap.
  - Options for the owner: serve the reads after each piece, or limit step 4 to the free room in the record queue.

## Optional improvements (not blocking)
- `end_reads` keeps `echo_held` set while any cooked read remains, even after the held read itself has ended. It recovers at the next drain, but recomputing it with `serve_reads` there would be exact.
- In ANSI GetConsoleInput, `record_utf8` and `held_unit` keep a surrogate half out of the queue. A Unicode read in between loses it. Mixing A and W reads on one console is rare.

## Checks run
| Check | Result |
|---|---|
| `cargo test -p rusty_conhost` (Linux, scratch target dir) | **104 passed, 0 failed** (including `every_fixture_replays_to_its_expected_effects` with the new `input-more` fixture) |
| `cargo clippy -p rusty_conhost --all-targets -D warnings` (Linux) | **clean** (Windows-only modules weren't linted) |
| `python3 .github/scripts/changes.py check` | **539 fragment(s) ok** |
| Fix-commit tests moved onto 197fae02 | 6 of 6 behaviour tests **red** there, green at head. The K2 tests use APIs that didn't exist before (`InputMore`, `feed(_, end)`), so they can't run at 197fae02. |
| Scratch probes (paste, record cache, peek while held) | executed; results above |

## Validation gaps
- **conhost source wasn't reachable.** The sandbox's proxy refused `github.com` ("user denied"), so I couldn't clone microsoft/terminal at `09beddc6`. That means:
  - I have no `path:line` citations for conhost's answers.
  - I couldn't check whether `InputBuffer::Read` (ANSI) pairs surrogates.
  - I couldn't check whether conhost's input state machine flushes a trailing ESC at the end of a read.

  The review's completion standard (a cited conhost answer for every API in the diff) is therefore **not met** for the parity axis. Re-run with GitHub access, or settle it with a probe.
- **Windows-only tests not run:** the `runtime.rs` tests (including `input_ends_where_a_write_ended_not_where_the_engine_cut`) and `tests/own_pty.rs`.
- **Proposed Windows probe** (`examples/conhost_probe.rs`): stall the reader past 80 KiB with a cooked read pending, then call `PeekConsoleInputW` and `GetNumberOfInputEvents`. Also check `ReadConsoleInputA` with 😀 against inbox ConPTY.
- **CI:** I didn't see the PR's CI or `required-gate` results.

## Verdict: **changes required** (F1, F2)
