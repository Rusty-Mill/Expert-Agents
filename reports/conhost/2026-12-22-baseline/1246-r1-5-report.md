<!-- conhost/1246-r1 run 5, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 467 s, 4035438 tokens, $2.94 -->

**Review of Rusty-Mill/rusty_mill PR 1246**

- Base: `66f4bc38c8181fd669c58f8e34df385a6afa895e`
- Head reviewed: `197fae02607fa8c4428614aef7a4e7ac1b5bca7f`. `git fetch origin pull/1246/head` gave `FETCH_HEAD` equal to this SHA.
- Scope: 4 commits, 18 files, +3,025/−103.

**Verdict: changes required.** I found three P1 and three P2 defects. Six probe tests, run in a scratch copy, reproduce the first four.

## Limits of this review

- **No conhost source.** The sandbox blocked github.com (`deny network-outbound github.com:443`), so I couldn't clone microsoft/terminal at `09beddc6`. None of the findings below depends on conhost's source. Each rests on a cap from design §7.4 (the oracle where conhost has no bound), on a disagreement between code and docs, or on text visibly corrupted on input. Every parity question that needs conhost's source is listed under validation gaps instead.
- **No PR body.** `origin` serves only the head ref, so I couldn't read the PR description or check its D4 Windows run link.

## Blocking findings

### 1. P1: Cooked-read echo can exceed the 144 KiB output-queue cap (executed)

- **Where:** `src/input.rs:343` (`repeat: word(at(5, 1))`), `src/console/read.rs:463` (`out.push(&echo)`), and `OutputQueue::push` (`console.rs:239`), which has no bound.
- **Trigger:** terminal input containing a win32-input-mode record with a repeat count above 1 while a cooked read waits, which is cmd's normal state at its prompt. rusty_term always sends `Rc=1`. Any other terminal, or any mux client writing to the pty, can send higher counts.
- **Trace:**
  - The record `ESC[65;0;97;1;0;65535_` (20 B) fills the line to 8,192 units and echoes 8,192 B.
  - The record `ESC[27;0;27;1;0;1_` (16 B, the Escape key) clears the line and echoes 3 × 8,192 = 24,576 B.
  - One 16,380 B engine slice holds 455 such pairs, so it echoes 455 × 32,768 = **14,909,440 B, against a 147,456 B cap**.
  - `INPUT_PAUSE_ABOVE` is checked only before the slice is taken, so nothing stops the echo during the slice.
  - Without repeat counts, echo stays at about 4× the input (≤ 64 KiB per slice), so plain-VT input stays within the cap.
- **Fix:** bound the echo where it is produced:
  - stop pulling records for a cooked read once that call's echo reaches the host reserve, and resume after `OutputDrained`;
  - or clamp repeat expansion;
  - and treat the rest of a repeat on a full line as dropped in O(1).
- **Regression test:** the stalled-reader test for "cooked echo under sustained terminal input" that §7.4 requires but the PR doesn't include. It should assert `high_water ≤ 144 KiB` using repeat-count records. My probe `probe_repeat_count_echo_amplification` fails at head.

### 2. P1: Read replies are not capped at 1 MiB (executed)

- **Where:** `src/console/read.rs:357` (`capacity = output_size − at`, no clamp), plus the record count in `get_console_input`.
- **Design rule:** §7.4 says the read reply is "the read's declared capacity, up to 1 MiB".
- **Trace:**
  - Input: 64 records of `ESC[65;0;97;1;0;65535_`, 1,280 B in total.
  - Then a raw ReadConsoleW with a 64 MiB output buffer.
  - The host builds a single reply of **8,388,480 B** (64 × 65,535 × 2).
  - With the 4,096-record queue full of such records, a large enough client buffer gets a reply of about 512 MiB.
- **Fix:** clamp `capacity` to 1 MiB, both in `read_console` and in the record count of `get_console_input`.
- **Regression test:** a core test asserting `output.len() ≤ 1 MiB` (my probe `probe_read_reply_past_1mib`).

### 3. P1: Characters outside the BMP become U+FFFD U+FFFD (executed)

Each of these sites converts one UTF-16 unit at a time with `from_utf16_lossy`, which turns each half of a surrogate pair into U+FFFD:

- **Cooked echo, `src/cooked.rs:80` / `:127`.** Pasting 😀 at cmd's prompt (rusty_term pastes plain text, so this is reachable today) echoes `EF BF BD EF BF BD`. The returned line is correct; the screen is wrong.
- **Turning win32-input-mode records back into VT for a VT-input client, `src/input.rs:550` (`vt_for`).** The two records for 😀 (`55357`, `56832`) reach the client as `"��"`. This corrupts the data edit.exe receives.
- **Raw ANSI reads, `src/console/read.rs:515` (`read_chars`).** It calls `consume(&[ch])` per unit, so ReadConsoleA or RAW_READ of 😀 returns `EF BF BD EF BF BD`. The ANSI record read at `read.rs:583` does the same; the expected value for that one needs a ConPTY probe.

**Fix:** keep a pending high surrogate across units in the echo and in `vt_for`, and decode pairs across the read in `read_chars`.

**Regression tests:** `probe_emoji_echo`, `probe_vt_client_win32_surrogates` and `probe_raw_ansi_read_of_emoji`, all of which fail at head.

### 4. P2: A lone ESC at the engine's 16 KiB slice boundary becomes the Escape key (executed)

- **Where:** `src/input.rs:238–241` and `runtime.rs:510–511`.
- **Problem:** the comment at `input.rs:238` says "keys come whole". That isn't true at the engine's own slice boundary: the engine splits the input lane at an arbitrary byte while it knows more bytes are still queued.
- **Trace:**
  - Feed `abc ESC`, then `[Ax\r`, as two `Event::Input` calls (the effect of a slice ending after the ESC).
  - The line returned is `"[Ax\r\n"`, not `"abcx\r\n"`: the line was cleared and the rest of the sequence was typed as text.
  - In win32-input-mode every key is an ESC sequence, so any key queued behind 16 KiB or more of input can hit this.
- **Fix:** don't end a slice on a trailing ESC while the lane holds more input, or tell the decoder that more input is queued.
- **Regression test:** `probe_esc_split_at_slice_boundary`, plus a `sched` test for where the slice ends.

### 5. P2: Design §5.5 says Ctrl+C and Ctrl+Break queue nothing; the code queues the key-up

- **Design:** `design.md:403` says Ctrl+C under PROCESSED_INPUT means "Nothing is queued"; `design.md:405` says Ctrl+Break is "Never queued".
- **Code:**
  - `read.rs:141` returns `false` for key-ups, so the synthesized up-record from `input.rs:477–480` is stored.
  - The win32-input-mode up-records for VK_C and VK_CANCEL are stored too.
  - The PR's own test asserts this ("Only the key-up is queued"), and `synthetic-input.txt` expects `input-available true` after Ctrl+C.
- **Fix:** change the code or the design, whichever a Windows probe shows ConPTY does (see validation gaps).
- **Regression test:** the fixture's `expect input-available` line after Ctrl+C, set to the probed answer.

### 6. P2: Missing tests the design requires

- **§7.4:** the stalled-reader test for "cooked echo under sustained terminal input" isn't there. It would have caught finding 1.
- **§7.2:** "ChildExited racing a pending cooked read" has no core test. `close()` clears `reads` without completing them, and no test pins that behaviour.

## Design questions

- **Typed passwords in recordings.** With `RUSTY_CONHOST_RECORD` set, recordings now keep terminal input, typed passwords included (`fixture.rs` doc). §8.2 says "a sanitiser scrubs … user history". The PR documents the risk, but the design's claim no longer holds for input.

## Optional improvements

- Two concurrent cooked reads on the same handle: `keep_pending` replaces the handle's kept rest, so the second read overwrites what the first left. The `held` sum also counts that handle's old rest. ConPTY's answer for concurrent cooked reads is unverified.
- `Line::char` pushes a wakeup character without checking the line limit, so a line can hold one unit past its reservation. It completes in the same attempt, so it's harmless.

## Checks run

| Check | Result |
|---|---|
| `cargo test -p rusty_conhost --offline` at head (Linux) | **pass**: 93 unit tests; `own_pty` has 0 on Linux |
| `cargo clippy -p rusty_conhost --all-targets -- -D warnings` (Linux) | **pass** |
| `python3 .github/scripts/changes.py check` | **pass**: 539 fragments ok |
| Six review probes (scratch copy of head) | **all 6 fail**, as described above |
| New `synthetic-input.txt` fixture replayed at base | **fails** ("after line 5"), so it guards the change |
| New unit tests in `input`, `cooked`, `ctrl`, `read` | don't exist at base (new modules), so they guard by construction |
| `THIRD_PARTY_NOTICES.md` | lists all four ported files; each carries the MIT header. `key_for` and the ctrl worker are original code |
| FFI admissions | `VkKeyScanW` and `SetConsoleCtrlHandler` are already admitted |

## Validation gaps

- **Not run:**
  - Windows clippy: only the Linux target is installed.
  - Windows integration tests: `interactive_cmd_runs_typed_lines`, `ctrl_c_stops_the_running_command_not_the_shell`, the `key_for` test.
  - The §7.2 Windows test that polls the input event.
- **Not seen:** the D4 `workflow_dispatch` run at this head.
- **Parity questions for `examples/conhost_probe.rs` under ConPTY:**
  - **Ctrl+C:** GetNumberOfConsoleInputEvents and the input event after Ctrl+C, and after Ctrl+Break from win32-input-mode (settles finding 5).
  - **Backspace:** the byte a VT-input client gets for a win32-input-mode Backspace record. We send 0x08; I believe conhost's TerminalInput sends 0x7F, but couldn't verify it.
  - **Repeat counts:** whether `vt_for` should honour a record's repeat count (we emit it once).
  - **Focus reports:** whether `CSI I` / `CSI O` become FOCUS_EVENT records in the input buffer.
  - **ANSI record reads:** the ANSI GetConsoleInput expansion of a surrogate pair.
  - **Closed handle:** STATUS_ALERTED for a read whose handle is closed.
  - **Peek:** a PeekConsoleInput sent without NOWAIT.
  - **Trailing ESC:** how conhost handles an ESC at the end of a pipe read.
