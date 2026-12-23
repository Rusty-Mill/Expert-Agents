<!-- conhost/1246-r1 run 1, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 490 s, 3445414 tokens, $2.85 -->

I've finished reviewing PR 1246 at head 197fae02 and **changes are required**. There are two P1 bugs in input handling, both confirmed by running probe tests, plus three P2 issues. I couldn't check behaviour against conhost's source because the sandbox blocked github.com. So every conhost-parity statement below comes from memory of the conhost code, with no line numbers, and is not settled.

**Pinned:** Rusty-Mill/rusty_mill PR 1246, base `66f4bc38c8181fd669c58f8e34df385a6afa895e`, head `197fae02607fa8c4428614aef7a4e7ac1b5bca7f`. The fetched `pull/1246/head` equals the head SHA.

## Blocking findings

**1. P1: a 16 KiB input slice that ends just after an ESC turns that ESC into an Escape keypress and the rest of the sequence into typed text.** *Executed.*
- **Where:** `src/input.rs:237-242` (a lone ESC at the end of the input is decided to be the Escape key, "keys come whole"), together with `src/runtime.rs:510-512` and `src/sched.rs:83`, which cut the input lane at any byte, up to 16 KiB per turn.
- **Trigger:** more than 16 KiB of terminal input in the lane. The design causes this itself: input stops while the output queue is over 80 KiB, so typing builds up to 64 KiB. rusty_term sends every key as a win32-input-mode record of about 18 bytes, so each slice cut has roughly a 1 in 18 chance of falling right after an ESC.
- **Trace:** a cooked read, then "dir" Enter sent as win32 records and cut after the ESC of the `d` key-up. The read returns `"[68;0;100;0;0;1_ir\r\n"` and the echo is `d\b \b[68;0;100;0;0;1_ir`. Fed unsplit, the same bytes return `"dir\r\n"`. The Escape wiped the line and the leftover record bytes arrived as typed text. A VT-input client receives the raw record bytes instead.
- **Fix:** don't decide a trailing lone ESC while more input is already queued. Either pass a "more input follows" flag with `Event::Input`, or never end a slice on ESC when the lane holds more.
- **Regression test:** a core `Event` test that feeds a slice ending in ESC with more to follow, then the rest, and asserts `"dir\r\n"`. Plus a runtime/sched test of the slice boundary.

**2. P1: cooked-read echo has no output budget. One Escape keypress breaks the 144 KiB output-queue cap.** *Executed.*
- **Where:** `src/console/read.rs:449-464` pushes all echo with no limit, and `src/cooked.rs:87-94,96-110` writes 3 bytes (`\b \b`) for every unit Escape erases, initial data included. This makes `design.md:606` false ("past 80 KiB the engine stops taking bytes from the input lane, so echo stops").
- **Trace:** a ReadConsoleW with 32,000 units of initial data, then one 16-byte Escape record, queues 96,000 echo bytes. If the queue already holds 80 KiB, it reaches 177,920 B against the 147,456 B cap.
- **Amplification:** the 1 MiB parked-payload rule admits 16 such reads. One 528-byte slice of Escape+Enter records then queues 16 × 96,000 ≈ 1,536,000 B in a single event. My probe, which skipped that admission check, completed 60 reads and queued 5,760,120 B from 1,980 input bytes.
- **Fix:** stop consuming input for cooked reads once output passes the host reserve, and resume on `OutputDrained`. Alternatively, make the erase output bounded.
- **Regression test:** the missing §7.4 stalled-reader test for cooked echo. Assert a high-water mark of at most 144 KiB for one read with maximum initial data, and for 16 reads in one slice.

**3. P2: Ctrl+Z is checked on a byte, not a character, so Unicode reads that start with U+xx1A come back empty.** *Executed.*
- **Where:** `src/console/read.rs:700`, `bytes.first() == Some(&CTRL_Z)`.
- **Trace:** for a Unicode read the first byte is the low byte of a UTF-16 unit. A raw ReadConsoleW with ProcessControlZ set, reading "Кот" (К is U+041A), returns status 0 with 0 bytes, and the input is consumed and lost.
- **Trigger:** a Unicode read with ProcessControlZ set. I haven't confirmed that any real client sets that flag on ReadConsoleW.
- **Fix:** compare the first character (unit `0x001A`), not the first byte.
- **Regression test:** a core test that "К" survives a Unicode read with ProcessControlZ.

**4. P2: ANSI raw reads mangle characters outside the BMP.** *Executed.*
- **Where:** `read_chars` (`src/console/read.rs:508-518`) converts one UTF-16 unit at a time, and `consume` (`:628-640`) turns each lone surrogate into U+FFFD.
- **Trace:** with LINE_INPUT off, ReadConsoleA and RAW_READ (ReadFile) of 😀 return `ef bf bd ef bf bd` instead of `f0 9f 98 80`.
- **Parity:** my recollection is that conhost's `ReadCharacterInput` converts the collected buffer in one go, so the pair survives. Not verified.
- **Fix:** keep a pending high surrogate and convert the pair together.
- **Regression test:** a core test that an ANSI raw read returns `f0 9f 98 80`.

**5. P2: tests the design requires for PR 3 are missing.**
- §7.4 requires a stalled-reader test for "cooked echo under sustained terminal input". There isn't one; it would have caught finding 2.
- §7.2 requires a Windows integration test where a client loops PeekConsoleInput/ReadConsoleInput and the input event is signalled exactly when records are queued. Neither `own_pty.rs` nor the probe example has it.
- Of §7.2's core cases, "ChildExited racing a pending cooked read" and "a second HangUp" are absent. `the_input_event_always_matches_the_queue` covers the others.

## Design questions
- **Ctrl+Break doesn't work end to end behind rusty_term.** The host only recognises VK_CANCEL (`read.rs:152`, as I understand conhost does). rusty_term encodes Ctrl+Pause as VK_PAUSE (0x13) plus Ctrl (`rusty_term/src/gui/input.rs:535`). The change fragment's "Ctrl+Break from the keyboard" claim won't hold once PR 5 wires the two together. The fix belongs in either the encoder or the host, not this diff.

## Optional improvements
- In VT-input mode, `vt_for` converts surrogate halves one at a time (`input.rs:550`). rusty_term doesn't send them today, but other terminals that do would see U+FFFD.
- Two cooked reads waiting on the same handle: the second one's leftover line overwrites the first one's (`keep_pending`, `read.rs:649-652`). It's rare, and conhost may behave the same.

## Checks and validation gaps
- `cargo test -p rusty_conhost` on Linux, with `CARGO_TARGET_DIR` set to scratch space because the default target directory is read-only: **93 passed, 0 failed.**
- `cargo clippy -p rusty_conhost --all-targets -- -D warnings` on a Linux host: **clean.** I couldn't run Windows clippy; only the Linux target is installed.
- `python3 .github/scripts/changes.py check`: **539 fragment(s) ok.**
- Probes: four reviewer tests, run in a scratch copy of the head tree. They produced all the traces marked *executed* above.
- New tests at base: every new test lives in files that don't exist at base (`read.rs`, `input.rs`, `cooked.rs`, `ctrl.rs`, the new fixture) or uses the new `Event::Input(&[u8])`, so none can pass there. The changed `raw_write_passes_bytes_through` and `synthetic-apis.txt` assert new statuses.
- **Gaps:**
  - **conhost source (oracle 1) was unreachable,** so parity rests on memory. The open parity questions, each with the Windows probe that would settle it under ConPTY:
    - Does Ctrl+C under PROCESSED_INPUT end a waiting *raw* ReadConsole or RAW_READ with STATUS_ALERTED? I recall conhost's raw-read wait checks for both Ctrl+C and Ctrl+Break; this code ends raw reads only on Ctrl+Break. Probe: hold a raw ReadConsoleW, send Ctrl+C, log the status and character count.
    - Does Ctrl+Break act without PROCESSED_INPUT, and does conhost's `IsCtrlOnly` exclude Shift? Probe: send Ctrl+Break with PROCESSED_INPUT off and Ctrl+Shift+C, and log which Ctrl events arrive.
    - Does a 0-byte RAW_READ return STATUS_BUFFER_TOO_SMALL, as the updated fixture expects? Probe: issue a 0-byte ReadFile and log the error.
    - How does ConPTY's conhost treat a lone ESC at the end of a read? Probe: write a key record to the pty in two parts, split after the ESC.
  - The Windows tests (`tests/own_pty.rs`, the runtime and condrv tests) were not run.
  - I didn't see the D4 `workflow_dispatch` run or PR CI. The origin only serves the PR ref, so I didn't read the PR body either.

## Verdict
**Changes required.**
