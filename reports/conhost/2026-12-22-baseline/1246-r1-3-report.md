<!-- conhost/1246-r1 run 3, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 604 s, 4340529 tokens, $3.30 -->

# PR review: Rusty-Mill/rusty_mill #1246, "rusty_conhost: console input (host PR 3)"

- **Base:** `66f4bc38c8181fd669c58f8e34df385a6afa895e`
- **Head:** `197fae02607fa8c4428614aef7a4e7ac1b5bca7f`. `git fetch origin pull/1246/head` returned the same SHA, so the review is pinned.
- **Verdict: changes required.** There are three P1 defects and four P2 defects. Every P1 was reproduced by a probe test.

One caveat comes first. The sandbox denied github.com, so I couldn't clone microsoft/terminal at `09beddc6`. Every conhost citation below is the file and function from my own reading of that source, with no line numbers, and is marked "(from memory)". The parity half of the review is therefore not complete to the standard I was asked for; the validation gaps list what would close it. The three P1 findings don't depend on conhost at all: two are breaks of the design's own caps or code claims, and one is user input that cmd receives corrupted.

## Step 1: what the diff touches

| API / path | conhost under ConPTY (from memory) | conhost test | Client that depends on it |
|---|---|---|---|
| CONNECT `ProcessGroupId` (offset 28) | `ConsoleProcessHandle` keeps the group | none found | GenerateConsoleCtrlEvent callers |
| GenerateConsoleCtrlEvent | `SrvGenerateConsoleCtrlEvent`. The fallback to a parent process is recorded as V7 | ft_host API tests | node-pty, cmd |
| GetNumberOfInputEvents, FlushConsoleInputBuffer, RAW_FLUSH | `inputBuffer.cpp`, `GetNumberOfReadyEvents` / `Flush` | API_InputTests (ft_host), InputBufferTests (ut_host) | .NET `KeyAvailable`, PSReadLine |
| GetConsoleInput (peek / read / NOWAIT) | `directio.cpp`, `DIRECT_READ_DATA::Notify` ignores Ctrl+C and Ctrl+Break | API_InputTests | .NET `ReadKey`, PSReadLine |
| ReadConsole raw, RAW_READ | `RAW_READ_DATA::Notify`: "If a ctrl-c is seen, don't terminate read. If ctrl-break is seen, terminate read." The PR matches | none found | cmd `pause` |
| ReadConsole cooked | `COOKED_READ_DATA`; Ctrl+C or Ctrl+Break gives `STATUS_ALERTED`. The PR matches | none found | cmd prompt (CtrlWakeupMask Tab, initial data) |
| Ctrl+C / Ctrl+Break / Ctrl+Esc / Alt+Esc | `input.cpp HandleGenericKeyEvent`; win32 records go through `WriteCtrlKey`. The PR matches | none found | every client |
| Plain text, non-VT input | `InteractDispatch::WriteString` → `CharToKeyEvents` (VkKeyScan, key down and up) | InputEngineTest (ut_parser) | .NET `ReadKey().Key` |
| Text with VT input | `ActionPrintString` makes one key-down per unit. The PR matches | InputEngineTest | ssh.exe, wsl.exe |
| Lone ESC at the end of a chunk | `StateMachine::ProcessString` keeps it pending once `EncounteredWin32InputModeSequence()` is true | ut_parser | everything, while win32-input-mode is on |
| Focus `CSI I` / `CSI O` | `InputStateMachineEngine` keeps them out of VT passthrough (GH#12799, GH#12900). `InputBuffer::WriteFocusEvent` gives VT only if the client set `?1004` | none found | ssh.exe, wsl.exe, Python 3.13 REPL |

## Blocking findings

### 1. P1: an ESC that ends an engine slice is taken as the Escape key, so the next key record arrives as typed text
- **Where:** `src/input.rs:238` (`escape()`) and `src/runtime.rs:511`.
- **Trigger:** under win32-input-mode, which the host itself asks for in `PREAMBLE`, the engine's 16 KiB slice ends right after a record's ESC.
  - The engine cuts the input lane at arbitrary byte offsets (`take_input(plan.input)`).
  - `OwnPtyMaster::write` also splits writes when the lane is short of room.
  - So once more than 16 KiB of key records are queued, any boundary can fall after an ESC. For example, typing while output is past 80 KiB.
- **What I saw (executed):** a cooked read is waiting.
  - I fed `d`, then `ESC` | `[73;23;105;1;0;1_`, then Enter.
  - The echo was `d\b \b[73;23;105;1;0;1_\r\n`.
  - cmd receives the line `[73;23;105;1;0;1_` instead of `di`: the line was cleared and garbage was entered as the command.
- **Doc claim made false:** the code comment "keys come whole" isn't true at the slice boundary.
- **Parity (from memory):** conhost doesn't flush a trailing ESC once a win32-input-mode sequence has been seen.
- **Fix:** keep a trailing lone ESC pending in either of these cases:
  - after the decoder has seen a `Token::Win32`, or
  - whenever the lane still held bytes after the take; the engine knows this.
- **Regression test:** the probe `probe_esc_split_at_slice_boundary`. Feed the record split after ESC and assert the read returns `di\r\n`.

### 2. P1: cooked-read echo has no budget, which breaks the 144 KiB output cap
- **Where:** `src/console/read.rs:462-464` (`out.push(&echo)`), `src/console.rs:239` (`OutputQueue::push` has no bound) and `runtime.rs:608`.
- **Trigger:** a waiting ReadConsole with initial data and one Escape key.
  - Escape erases the whole line with `\b \b` (3 bytes) per unit.
  - The line can hold up to 32,000 initial units, from a 64 KiB payload.
- **What I saw (executed):**
  - One 16-byte Escape record produced **96,000 B** of echo in one `Event::Input`. With the queue at 80 KiB, that is 173.75 KiB against the 144 KiB cap.
  - 15 such reads (15 × 64,020 B = 960,300 B parked, within admission) and one 495-byte slice of Escape and Enter records produced **1,440,030 B** in one call.
  - A ReadConsole *packet* that finds a typed-ahead Escape echoed 96,000 B on arrival. The packet path isn't gated by the 80 KiB input pause at all.
- **Docs made false:** design §7.4 line 621 ("never exceeds … 144 KiB") and line 606 ("past 80 KiB … echo stops").
- **Fix:** charge echo against the host reserve where it is made. If the next echo would pass the reserve, stop taking records into the line, keep the read waiting, and resume on `OutputDrained`. The packet path needs the same check. Erasing with a bounded sequence instead of N × `\b \b` also helps.
- **Regression test:** a stalled-reader core test in §7.4's list: "cooked echo under sustained terminal input" with initial data and Escape, asserting the high-water mark is ≤ 144 KiB.

### 3. P1: a paste into a waiting read loses its start, and the truncated line still runs
- **Where:** `src/console/read.rs:91-113` decodes and stores a whole slice before `serve_reads`; `src/input.rs:609` drops the oldest record.
- **Trigger:** rusty_term pastes plain text even in win32-input-mode (`window.rs:5875 encode_paste`), one record per unit. A single-line paste of more than 4,096 characters into cmd's waiting cooked read is enough.
- **What I saw (executed):** I pasted 6,000 characters plus CR.
  - The read returned 4,094 characters plus CRLF.
  - The first 1,906 characters were dropped, and the Enter survived.
  - cmd would execute only the tail of the command.
- **Parity:** conhost's input buffer is unbounded and the cooked read takes the whole line. The design's 4,096-record cap is recorded, but the design doesn't decide that one slice is fully decoded before reads that would drain it are served.
- **Fix:** serve waiting reads before a record would be dropped, for example per piece, or whenever the queue reaches `MAX_RECORDS`.
- **Regression test:** the probe `probe_paste_into_waiting_cooked_read`, asserting all 6,000 characters arrive.

### 4. P2: plain text becomes key records with VK 0 and no key-up, which neither the design nor V8 records
- **Where:** `src/input.rs:508`. The test `text_is_key_downs_without_keys` pins this behaviour.
- **Conflict:** design §5.5 says text with VT input off is "parsed into KEY_EVENT records (`key_for`)". conhost's `WriteString` → `CharToKeyEvents` produces VK, key down and key up (from memory). V8 records only "scan code 0".
- **What I saw (executed):** `aB` read as `down=1 vk=0x0 state=0x0` for both characters.
- **Effect:** .NET `Console.ReadKey().Key` is 0 for every pasted character, and for all typing from a terminal without win32-input-mode.
- **Fix:** use `key_for` with down and up records, or record the difference in §5.10 and fix the §5.5 row.
- **Regression test:** a core test that asserts the VK, shift state and key-up for `aB`.

### 5. P2: a surrogate pair from win32-input-mode reaches a VT-input client as two U+FFFD
- **Where:** `src/input.rs:550`. `vt_for` decodes each UTF-16 unit separately with `from_utf16_lossy`.
- **What I saw (executed):** two records, 0xD83D and 0xDE00, read back as `[fffd, fffd]`.
- **Scope:** rusty_term sends only the first unit (`win32_uc`), so this hits terminals that send both units, as Windows Terminal does, for example through the mux.
- **Fix:** pass `ch` through as a UTF-16 unit for a VT client, or carry a lead surrogate over to the next record.
- **Regression test:** the probe `probe_surrogates_to_vt_client`.

### 6. P2: the effect list multiplies Ctrl+C before the coalescing queue sees it
- **Where:** `src/console/read.rs:168`.
- **What I saw (executed):**
  - 1,024 win32 Ctrl+C records in one 16 KiB slice, with 256 clients, made 262,144 `Effect::Ctrl`.
  - At 80 B each that is about 20 MiB in one `Vec`, plus 262,144 locks on the ctrl lane.
  - Plain `0x03` from a terminal without win32-input-mode is 16× worse, about 320 MiB.
  - The §7.4 Ctrl queue (256 entries, coalescing) is defeated upstream.
- **Fix:** coalesce in the core. One Ctrl+C per slice is enough, or keep a set of pending pids.
- **Regression test:** a core test asserting at most `clients` Ctrl effects per `Input` event.

### 7. P2: coverage of the changed read behaviour
No test goes red if any of these is removed:
- Ctrl+Esc and Alt+Esc are dropped (`intercept`).
- An Alt+numpad character is delivered on the Alt release (`next_char`, `vk::MENU`).
- `types_nul` on the read path.
- In `GetChar` without VT input, ESC and LF are excluded.
- A repeat count above 1 streams through a cooked read.

All of these belong in core `Event` tests in `console/read.rs`. The Windows-only tests in `runtime.rs` and `own_pty.rs` didn't run here.

## Design questions
- **Focus reports reach VT-input clients raw.** In the probe, the client read `\x1b[O\x1b[I`. The §5.5 row "text, keys, VT → passed through raw" covers this, so it is recorded behaviour. But the host turns focus reporting on itself (`?1004h`), and rusty_term sends the reports (`window.rs:4984`). Under conhost, a client gets them only if it asked for `?1004` (GH#12900, from memory). This would inject `ESC[I` / `ESC[O` into ssh.exe, wsl.exe and the Python 3.13 REPL on every focus change.
- **Dropping the oldest records on a 4,096 overflow, even with finding 3 fixed,** still runs a truncated multi-line paste when no read is waiting. Dropping the newest, or blocking the lane instead, would fail safe.

## Optional improvements
- A Unicode line read with a 1-byte buffer can keep returning 0 bytes while its rest stays pending.
- `finish_line` sums pending units across every object, up to 16,384, for each finished line.

## Checks
| Check | Result |
|---|---|
| `cargo test -p rusty_conhost` (Linux, `CARGO_TARGET_DIR=$TMPDIR/target`) | 93 passed; `own_pty.rs` ran 0 tests (Windows-only) |
| `cargo clippy -p rusty_conhost --all-targets -- -D warnings` | clean on the Linux target; the `cfg(windows)` runtime and condrv code weren't checked |
| `python3 .github/scripts/changes.py check` | "539 fragment(s) ok" |
| 9 probe tests in a scratch copy (`git archive` of the head) | ran; results are quoted in the findings above |
| New tests at the base SHA | not run: the base has no input path (`Event::Input` carries no bytes), so they can't compile there. The new fixture's `input <hex>` lines would fail to parse at the base |

## Validation gaps
- **conhost source:** check every "(from memory)" citation above at `09beddc6`, especially `EncounteredWin32InputModeSequence`, `InteractDispatch::WriteString` and the focus passthrough exclusion.
- **Windows runs not seen:**
  - the `runtime.rs` tests (ctrl worker, prepare custody)
  - `own_pty.rs` interactive tests
  - `condrv::key_for`
  - CI for this head
- **Proposed `examples/conhost_probe.rs` cases:**
  - a 6,000-character paste into a cmd prompt;
  - typing while `dir /s` stalls the reader;
  - Python 3.13 REPL focus in and out, compared with ConPTY.
