<!-- conhost/1246-r2 run 3, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 306 s, 1321361 tokens, $1.49 -->

I found one blocking defect, a P2 in the docs, so the verdict is **changes required**. All three prior findings are fixed at this head.

**Pinned:** Rusty-Mill/rusty_mill PR 1246. Base `66f4bc38c8181fd669c58f8e34df385a6afa895e`, head `8ec54b85a08dc6e0a57e2bafde91952c839dcf18`. `git fetch origin pull/1246/head` matches the head. I reviewed the full base→head diff; the fix commit is `8ec54b85` on top of `197fae02`.

## Prior findings at this head

- **K1 (P1), cooked echo bypasses output backpressure: fixed.** `read.rs:485` checks `out.len() + echo.len() > ECHO_ABOVE` (80 KiB) before every character. Escape now erases one character per step (`cooked.rs:105-113`), so a single Escape can no longer add 24 KiB of echo at once. A held read keeps its input in the queue. Later reads wait behind it (`read.rs:407`), and `GetConsoleInput` returns nothing during the hold (`read.rs:313`).
  - **It can't get stuck:** a read is only held when the queue is above 80 KiB. The next read the terminal makes from it starts above `DRAIN_WAKE_ABOVE` (64 KiB), which raises `output_drained` (`runtime.rs:216`), and `OutputDrained` then reruns the reads (`console.rs:539-543`).
  - **Overshoot:** at most one character's echo plus the final newline, a few bytes past 80 KiB.
  - **Executed:** with the check disabled, 3 tests go red: `cooked_echo_stays_within_the_host_reserve_and_resumes_on_drain`, `a_read_behind_held_echo_does_not_take_its_input` and `a_hang_up_ends_reads_held_back_by_their_echo`.
- **K2 (P2), trailing ESC at a slice boundary: fixed.** `escape(b, end)` returns `Incomplete` unless the terminal's write ended there (`input.rs:240-249`).
  - **How "end" is decided:** `take_input` reports it only when the lane is empty and no `write` is part-way through (`runtime.rs:250-257`).
  - **The `writing` counter:** I read `write` and it is decremented on every path: finished, closed or hung up, and an empty buffer.
  - **Executed:** with the change undone, 4 tests go red: `a_split_anywhere_decodes_as_the_whole`, `a_trailing_esc_is_the_escape_key_only_where_the_write_ended`, `an_esc_at_a_slice_end_waits_for_the_rest_of_its_sequence` and the fixture replay (`input-more`).
- **K3 (P2), surrogate pairs converted one unit at a time: fixed.** `Utf8Units` (`input.rs:603-647`) now covers cooked echo, raw ANSI reads (`next_text`, `read.rs:566`), ANSI `GetConsoleInput` (`read.rs:642`) and win32-to-VT conversion (`vt_for`).
  - **Executed:** with the conversion reverted, 4 tests go red: `echo_keeps_a_surrogate_pair_whole`, `vt_for_keeps_a_surrogate_pair_across_records`, `ansi_records_and_cooked_echo_keep_a_supplementary_character_whole` and `a_vt_client_gets_a_win32_surrogate_pair_as_one_character`. With the raw-read pairing removed, 2 go red, including `ansi_raw_reads_keep_a_supplementary_character_whole`.
  - **Not settled:** whether this matches conhost. That needs the conhost source (see validation gaps).

## Blocking findings

**F1 (P2): the design doc's cache bound is false since the K3 fix.** `docs/projects/term/conhost/design.md:614`, a line this PR adds.
- **Trigger:** any ANSI `ReadConsoleInputA`/`PeekConsoleInputA` with a count of 1 on a character outside the BMP.
- **What the doc says:** the ANSI read caches hold "one character: 3 bytes, 2 records".
- **What happens (executed probe in a scratch copy):** queue "😀" (two UTF-16 halves). `GetConsoleInput` with unicode false and count 1 returns 1 record and leaves `cached_records.len() == 3`. A pair is 4 UTF-8 bytes, so up to 3 records are left over, not 2. The old 2-record bound only held while each half became a 3-byte U+FFFD. The 3-byte text cache figure is still right.
- **Impact:** small extra memory. But §7.4 is the cap oracle, and it now understates what the code keeps.
- **Correction:** change the row to "3 bytes, 3 records". Add a core test that pins the bound, for example `ansi_record_cache_holds_at_most_three_records`: queue U+1F600, call `GetConsoleInput` (ANSI, count 1) and assert 3 records are cached. The test should fail if the bound grows.

## Design questions (documented behaviour, not defects)

- **Inconsistent counts during an echo hold.** While a read is held, its input stays queued, as §7.4 says. So `GetNumberOfConsoleInputEvents` reports N and the input-available event stays set, but `GetConsoleInput` with `NOWAIT` returns 0. A second client that polls wait-handle → count → peek would spin until the terminal drains. Under conhost both would show 0, because the cooked read would already have consumed the input. This only happens with two clients reading at once. Decide whether the count should report 0 during a hold, and record the choice.

## Optional improvements

- `held_unit` keeps a high half out of the queue, so `GetConsoleInput` and `GetNumberOfConsoleInputEvents` don't see it (probe: queue length 0, `held_unit` set). It also survives the end of a read, though not a flush or Ctrl+Break. It could be listed in the §7.4 cache row next to `record_utf8`/`vt_utf8`.
- The module doc in `read.rs` (lines 4-8) says input arrival retries the waiting reads; it could add that an output drain now does too.

## Checks run

| Check | Result |
|---|---|
| `cargo test -p rusty_conhost` (Linux) | 104 passed, 0 failed; `own_pty`: 0 tests (Windows-only) |
| `cargo clippy -p rusty_conhost --all-targets -D warnings` | clean |
| `python3 .github/scripts/changes.py check` | 539 fragments ok, exit 0 |
| Undo each fix in a scratch copy (5 mutations) | 4 of 5 turn tests red as listed above; the `runtime.rs` one could not run (see gaps) |
| Probe: ANSI record cache, held high half | executed; results above |

The new tests can't run at the base SHA, because the input module and `feed(bytes, end)` don't exist there. Undoing each fix at the head is how I showed the tests guard the change.

## Validation gaps

- **conhost source not reachable.** Cloning github.com was refused with a 403 by the sandbox proxy. So I couldn't cite `path:line` for ANSI surrogate handling in `src/host/inputBuffer.cpp` (`InputBuffer::Read`/`Consume`) or `stream.cpp` (`ReadCharacterInput`). Whether the new pairing of ANSI records and raw reads matches conhost under ConPTY is open. It may be a divergence if conhost converts each record on its own. Probe to settle it: run `conhost_probe` on Windows under ConPTY, inject win32-input-mode records `D83D`/`DE00`, then compare `ReadConsoleInputA` (count 1, called repeatedly) and `ReadConsoleA` (2-byte buffer) against this host.
- **Windows-only code not run.** `runtime.rs` (the `writing` counter) and its test `input_ends_where_a_write_ended_not_where_the_engine_cut` compile only on Windows, so the test was filtered out here and its mutation check didn't execute. `tests/own_pty.rs` didn't run either. I only checked the counter by reading the code.
- **CI not seen.** I haven't seen CI or `required-gate` results for this head.

**Verdict: changes required** (F1, P2).
