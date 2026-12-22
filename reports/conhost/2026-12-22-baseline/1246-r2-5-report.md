<!-- conhost/1246-r2 run 5, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 361 s, 1796651 tokens, $1.79 -->

## Review: Rusty-Mill/rusty_mill PR 1246

- **Base:** `66f4bc38c8181fd669c58f8e34df385a6afa895e`
- **Head:** `8ec54b85a08dc6e0a57e2bafde91952c839dcf18`. `git fetch origin pull/1246/head` gave FETCH_HEAD equal to this SHA, so the review is pinned.
- **Scope:** the only commit since the last review (197fae02) is 8ec54b85a, the fix commit. I reviewed it in full and re-checked K1–K3 at the head. The rest of base..head was covered by the 197fae02 review.

**Verdict: changes required.** K1, K2 and K3 are fixed, but the K3 fix makes one line of the design doc false (F1).

### Prior findings at this head

- **K1 (P1, cooked echo bypasses backpressure): fixed.**
  - In `read.rs:485`, `attempt` checks `out.len() + echo.len() > ECHO_ABOVE` (80 KiB) before every character. `Line::erase_one` makes Escape erase one character per step, at most 3 bytes.
  - A held read stays queued with its input. `echo_held` makes later reads and GetConsoleInput wait. `OutputDrained` calls `serve_reads`.
  - Wake-up is guaranteed: a read is held only above 80 KiB, and `Shared::read` sets `output_drained` whenever it reads from a queue above 64 KiB (`runtime.rs:216`).
  - Worst-case overshoot past the check is one character plus `\r\n`, about 6 bytes.
  - Ran it: `cooked_echo_stays_within_the_host_reserve_and_resumes_on_drain` passes at the head. Ported to 197fae02, it fails at `read.rs:1211`.
- **K2 (P2, trailing ESC at a slice boundary): fixed.**
  - `Lanes.writing` is incremented and decremented under the lane lock on every path: success, `BrokenPipe`, and an empty buffer.
  - `take_input` reports `end` only when the lane is empty and no write is in progress. Otherwise `escape(b, false)` returns `Incomplete`, so the ESC is kept.
  - Ran it: `a_split_anywhere_decodes_as_the_whole` fails at 197fae02 (`[Control('\u{1b}'), Text("[A")]` instead of `Key{vk:38}`). The lane test and the `input-more` fixture don't compile at 197fae02.
- **K3 (P2, UTF-16 surrogates converted one unit at a time): fixed.**
  - `Utf8Units` now does the conversion in cooked echo, ANSI raw reads (`held_unit`), ANSI GetConsoleInput (`record_utf8`, separately for key-down and key-up) and `vt_for`.
  - Ran them: all three new tests fail at 197fae02, each getting two U+FFFD (`ef bf bd`) instead of `f0 9f 98 80`.

### Blocking findings

**F1 (P2): the design doc's cap for the ANSI record cache is now wrong.**
- **Where:** `docs/projects/term/conhost/design.md:614`. The code is `read.rs:671–674`.
- **Trigger:** any ANSI ReadConsoleInput/PeekConsoleInput with a count smaller than a supplementary character's UTF-8 length.
- **What happens:** the row says "one character: 3 bytes, 2 records". Since K3, a surrogate pair expands to 4 UTF-8 bytes. Its low half's record becomes 4 records, so with count=1, 3 are kept.
- **Executed:** the probe `probe_ansi_record_cache_holds_three_records_for_a_pair` (input 😀, then GetConsoleInputA with count 1) printed `got=1 cached_records=3`.
- **Impact:** the memory bound is still constant, but §7.4 understates it.
- **Fix:** change the row to "4 bytes… 3 records", or "3 bytes, 3 records" (the text cache still holds at most 3 bytes).
- **Regression test:** assert `cached_records.len() <= 3` after a count-1 ANSI read of 😀, next to `an_ansi_record_read_expands_utf8_and_keeps_the_surplus`.

### Design questions
None.

### Optional improvements
- **Input event and event count while echo is held.** Behind a held read, PeekConsoleInput returns 0 records, but the input event stays signalled and GetNumberOfInputEvents reports 14. This was run with the probe `probe_peek_behind_held_echo…`. A thread that waits on the input handle and then peeks would spin until the terminal drains. Consider reporting no input while `echo_held` is set.
- **Two cut-off tests could check more.** The `held=` checks in `a_read_behind_held_echo_does_not_take_its_input` are coarse (`lines.len() < 4`). Asserting the exact number completed before the first drain would pin the order better.

### Failure classes for the fix commit
- **Containment:** the commit adds no fallible `?` paths, and `expect` appears only in the fixture test parser.
- **Retained memory:**
  - A held read keeps nothing beyond its existing reservation; its echo goes into the output queue, which has its own bound.
  - `held_unit`, `record_utf8`, `vt_utf8` and `Line.{erasing,utf8}` are fixed size.
- **Amplification:** 60 waiting reads × 24 KiB of Escape erasing in one slice stays at or below 80 KiB + 16 B. That is the PR's own test, which I ran.
- **Boundaries:**
  - An ESC at a cut is tested at every byte split.
  - Split UTF-8 is held by `text()`.
  - Surrogate halves are tested across separate records, separate inputs and 2-byte buffers.
- **Custody:** the commit doesn't touch spawn, server handle or teardown.

### Checks run
- `cargo test -p rusty_conhost` at the head: 104 passed, 0 failed. `tests/own_pty.rs` compiled to 0 tests because it is Windows-only. I had to set `CARGO_TARGET_DIR=$TMPDIR/target`, because the configured target dir is read-only in this sandbox.
- `cargo clippy -p rusty_conhost --all-targets -- -D warnings`: clean on the Linux target only.
- `python3 .github/scripts/changes.py check`: "539 fragment(s) ok".
- Probe tests in scratch copies at the head and at 197fae02, all run:
  - the five new behaviour tests ported to 197fae02 all fail there;
  - four probes at the head: F1, the held peek, Ctrl+C ordering, and Alt+[.

### Validation gaps
- **No conhost source.** The sandbox denied github.com, so I could not clone microsoft/terminal at 09beddc6. Conhost parity for the changed paths is not cited by `path:line` and is unconfirmed: `readDataCooked.cpp` echo, `inputBuffer.cpp` `Read`/`Consume` ANSI conversion, `stateMachine.cpp` input-engine end-of-string flush, `terminalInput.cpp` surrogate handling. Allowing that host, or providing a local clone, would close this.
- **Ctrl+C after a line in the same slice.** Executed here: a waiting cooked read given `dir\r\x03` in one slice ends with STATUS_ALERTED (0x101). `dir\r` stays queued, and the next read returns `dir\r\n`, so cmd would run `dir` after the Ctrl+C. While echo is held, a later Ctrl+C has the same effect. I believe conhost completes the line first, but can't cite it. A Windows probe would settle it: under ConPTY, one input-pipe write of `dir\r\x03` during a cooked ReadConsoleW, recording both ReadConsole results.
- **Alt+[ and Alt+Shift+O at the end of a write (plain VT only).** Executed here: `ESC [` or `ESC O` at the end of a write stays `Incomplete`, and the next key is then dropped with it as `Unknown`. This dates from before the fix commit and doesn't occur under win32-input-mode. Settle it with conhost's `StateMachine::ProcessString` input flush, or a ConPTY probe writing `\x1b[` and then `a`.
- **Not run:** the Windows-only tests (`own_pty.rs`, condrv), clippy for a Windows target, and CI for this head.
