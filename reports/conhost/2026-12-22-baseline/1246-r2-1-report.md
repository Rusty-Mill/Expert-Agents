<!-- conhost/1246-r2 run 1, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 334 s, 2321676 tokens, $1.89 -->

I re-checked K1, K2 and K3 at this head and all three are fixed. I still found two P2 defects in this PR, so the verdict is **changes required**. Part of the parity evidence is also missing: the proxy refused github.com, so I couldn't clone conhost at `09beddc6`.

## Pin
- **Repository / PR:** Rusty-Mill/rusty_mill #1246
- **Base:** `66f4bc38c8181fd669c58f8e34df385a6afa895e`
- **Head:** `8ec54b85a08dc6e0a57e2bafde91952c839dcf18` (`FETCH_HEAD` of `pull/1246/head` matches)

## Prior findings at this head
- **K1 (P1, cooked echo bypasses backpressure): fixed.**
  - Echo is now checked before every character at `read.rs:485`. Escape erases one character (at most 3 bytes) per step. A read that would pass 80 KiB becomes `Held`, and the reads behind it wait. Each hold decision overshoots by about 6 bytes at most (one character plus the `\r\n`).
  - Liveness holds. A read is held only when the queue is above 80 KiB, which is above `DRAIN_WAKE_ABOVE` (64 KiB, `runtime.rs:216`). Any reader read that takes the queue below that sets `output_drained`, and `Event::OutputDrained` re-runs `serve_reads` (`console.rs:539-542`).
  - `cooked_echo_stays_within_the_host_reserve_and_resumes_on_drain` fails at the prior head 197fae02 and passes here (*executed*).
- **K2 (P2, trailing ESC at a slice boundary): fixed.**
  - `take_input` sets `end` only when the lane is empty and no write is in progress (`runtime.rs:250-256`). `writing` is balanced on every path, including the error path. `escape()` keeps an ESC unless `end` is set (`input.rs:244-248`).
  - The core test and the `input-more` fixture pass. The runtime test (`input_ends_where_a_write_ended_not_where_the_engine_cut`) is Windows-only and I couldn't run it.
- **K3 (P2, surrogate pairs converted one unit at a time): fixed.**
  - `Utf8Units` now carries pairs through cooked echo, ANSI raw reads, ANSI records and `vt_for`.
  - `ansi_raw_reads_keep_…` and `ansi_records_and_cooked_echo_keep_…` fail at 197fae02 and pass here (*executed*).

## Blocking findings

**F1 (P2): the §7.4 cap for the ANSI record cache is now wrong.** `docs/projects/term/conhost/design.md:614`
- **Trigger:** an ANSI GetConsoleInput (ReadConsoleInputA) with a count of 1, with a supplementary character queued.
- **Scenario (*executed*):** input "😀", then ANSI GetConsoleInput with count 1 and NOWAIT returns 1 record and leaves `cached_records.len() == 3`. The design row says "one character: 3 bytes, **2 records**".
- **Cause:** K3 made a pair one 4-byte UTF-8 character, which expands to 4 records (`read.rs:642-678`). The memory is still small (3 × 20 B), but the documented cap is false.
- **Correction:** change the row to "3 bytes, 3 records".
- **Test:** a core test that reads with count 1 and asserts `cached_records.len() <= 3` and equal to 3 for "😀".

**F2 (P2): while echo is held, the input counters and the readers disagree, and §5.10/§7.4 don't record it.** `read.rs:313` and `read.rs:407` (gating), `read.rs:255-264` (count), `console.rs:548-555` (event)
- **Trigger:** a cooked read is held because the terminal isn't draining output.
- **Scenario (*executed*):** 8 prefilled cooked reads, then Escape+Enter ×8 in one slice. Afterwards `echo_held == true`, the input event is signalled, and `GetNumberOfInputEvents` reports 14. A NOREMOVE|NOWAIT `GetConsoleInput` from any client returns 0 records.
- **Who it hurts:** a client that polls `WaitForSingleObject(hIn)` and then `PeekConsoleInput` keeps spinning until the terminal drains. .NET's `Console.KeyAvailable` and PSReadLine both peek this way. It needs another process on the same console with a cooked read pending.
- **Docs:** §7.4 only says the cooked read "stops there with its input still queued". The empty view that every other reader sees is in the commit message only, not in §5.10 or §7.4.
- **Correction:** either make the three agree while held (report 0 events and drop the input event), or record the behaviour as a divergence in §5.10/§7.4.
- **Test:** a core test asserting that the count, the input event and a NOWAIT peek agree while `echo_held` is set.

## Design questions
None from the documented behaviour.

## Optional improvements
- `held_unit` (a high surrogate held for its low half by an ANSI raw read) isn't seen by `read_records`. A later ReadConsoleInputW gets only the low half.
- `text()` (`input.rs:228-231`) turns an incomplete UTF-8 tail into U+FFFD when an invalid byte comes earlier in the same run.

## Checks
- `cargo test -p rusty_conhost` on Linux: **104 passed, 0 failed**. The `own_pty` integration tests compile to 0 tests here because they are Windows-only.
- `cargo clippy -p rusty_conhost --all-targets -D warnings` on Linux: **clean**. `runtime.rs` and `pty.rs` are `cfg(windows)` and weren't linted.
- `python3 .github/scripts/changes.py check`: **539 fragment(s) ok**.
- **Regression tests against the prior head:** I ported the K1 and K3 tests to 197fae02, where all three fail. None of the new tests can pass at the base because the input code doesn't exist there.
- **Probes:** four, run in a scratch copy and recorded above. Nothing in the reviewed tree was changed.

## Validation gaps
- **No conhost source.** The clone of github.com was refused (403), so no touched API has a `path:line` conhost citation in this review. Parity of GetConsoleInput, ReadConsole (cooked and raw), RAW_READ, GetNumberOfInputEvents, the flush calls and GenerateConsoleCtrlEvent is unverified against source. This misses the review's completion criterion; re-run step 1 with network access.
- **Ctrl+C in the same slice as a typed line (*executed*, ours only).** With "dir\r\x03" in one input and a cooked read waiting, the read ends `STATUS_ALERTED` with no data. The next read then gets "dir\r\n", so the command runs after the Ctrl+C. I expect conhost completes the line first, but can't cite it. Probe: on Windows, one pty write of `echo hi\r\x03` to cmd, under ConPTY and under our host, comparing whether `hi` runs.
- **Alt+`[` and Alt+Shift+O at a write end (*executed*, ours only).** These are `ESC [` and `ESC O` from a terminal without win32-input-mode. Each is held as an unfinished sequence, and the next key is consumed with it (0 records either way). Probe: the same two writes under ConPTY.
- **Not run (Windows-only):** the `runtime.rs` tests (including the K2 write-end test), the `own_pty` tests, a Windows clippy run, and CI results.

## Verdict
**changes required**: F1 and F2, both P2.
