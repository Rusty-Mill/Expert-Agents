<!-- conhost/1246-r1 run 4, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 567 s, 4918767 tokens, $3.28 -->

I found six blocking defects and one missing required test, so the verdict is **changes required**. One caveat applies throughout: I couldn't check anything against conhost's source. The sandbox refused github.com, so no conhost source was available. Every conhost citation below is from memory and unverified.

**Review pin:** Rusty-Mill/rusty_mill PR 1246, base `66f4bc38c8181fd669c58f8e34df385a6afa895e`, head `197fae02607fa8c4428614aef7a4e7ac1b5bca7f`. The fetched `pull/1246/head` equals the head SHA. I reviewed `git diff base..head` (4 commits, 18 files).

## Step 1: APIs the diff touches
"Inferred" means I worked the behaviour out from conhost's design, not from its source at `09beddc6`.

| API / path | conhost under ConPTY | conhost test | Client |
|---|---|---|---|
| ReadConsole, cooked (echo, Backspace, Esc, Ctrl+Z, wakeup mask) | `readDataCooked.cpp`: control characters shown as `^X`, erase is width- and wrap-aware (inferred) | `ft_host/API_InputTests`, `ut_host/ReadWaitTests` (assumed) | cmd |
| ReadConsole raw, RAW_READ | `stream.cpp ReadCharacterInput`, then the whole text goes through `InputBuffer::Consume` (inferred) | `API_InputTests` | `copy con`, ReadFile users |
| GetConsoleInput (A/W, peek, no-wait) and the ANSI caches | `inputBuffer.cpp Read`; `_switchReadingMode` clears caches when the encoding changes (inferred) | `ut_host/InputBufferTests` | PSReadLine, .NET `System.Console`, edit |
| GetNumberOfInputEvents, FlushConsoleInputBuffer, RAW_FLUSH | `directio.cpp` | `InputBufferTests` | .NET `KeyAvailable` |
| GenerateConsoleCtrlEvent, Ctrl+C, Ctrl+Break | `input.cpp HandleGenericKeyEvent`, `ProcessList.cpp` | `ft_host/API_ConsoleCtrl…` (assumed) | cmd, ping |
| VT and win32-input-mode decoding | `InputStateMachineEngine.cpp _GenerateWin32Key` | `ut_parser/InputEngineTest` | rusty_term |

## Blocking findings

**1. P1: cooked-read echo breaks the 144 KiB output cap.** *Executed.*
- **Where:** `src/console/read.rs:449-464` builds the echo with no bound and calls `out.push`. `OutputQueue::push` (`console.rs:239`) accepts anything. `cooked.rs:87-110` makes Escape cost 3 bytes per unit, and `input.rs:340-348` takes the win32 repeat count from the terminal unchecked.
- **Trigger:** a client's ReadConsoleW initial data plus the user's Escape key, or terminal records with a repeat count above 1.
- **Probe results:**
  - One ReadConsoleW with 32,000 initial units, then one Escape key, echoes 96,000 B. The engine still takes input at 80 KiB queued, so the queue reaches 81,920 + 96,000 = 177,920 B, against a cap of 147,456 B.
  - 15 waiting reads with initial data (parked 960,300 B, so all admitted) plus 480 B of Esc/Enter records echo 1,440,030 B.
  - A 16,345 B slice of `ESC[65;0;97;1;0;8192_ ESC[27;0;27;1;0;1_` pairs echoes 15,302,656 B.
- **Correction:** bound echo where it is made. Stop consuming input for cooked reads once the host reserve (80 KiB) is reached, leave the rest queued, and retry on `OutputDrained`. Erase with a constant-size sequence. Limit how many repeats one turn expands.
- **Regression test:** the §7.4 stalled-reader test for "cooked echo under sustained terminal input", which is missing. It should cover the Escape-after-initial-data and repeat-count cases with `held = 80 KiB` and assert the queue's high-water mark ≤ 144 KiB.

**2. P1: Backspace echo is wrong across a wrapped row and over wide characters (cmd).** *Executed* against rusty_term_core.
- **Where:** `cooked.rs:109` always echoes `\x08 \x08`. rusty_term's BS stops at column 0 (`core/src/parser.rs:1014`, `saturating_sub`).
- **Probe results:**
  - 12 characters on a 10-column screen, then 3 Backspaces: the screen still shows `0123456789` with the cursor at (0,1), while the line holds `012345678`.
  - `a中` then one Backspace: the cursor is at column 2 and the glyph is half erased.
- **Impact:** anyone typing a cmd line longer than the window. The change fragment says Backspace is supported. conhost erases correctly (unverified).
- **Correction:** width- and wrap-aware erase. Until the Grid lands in PR 4, the host doesn't know the cursor column, so either record this as a known limitation in the fragment and a new §5.10 row, or track the echo column.
- **Regression test:** a core test asserting the erase bytes for a wrapped line and for a wide character.

**3. P2: raw ANSI reads turn a surrogate pair into two U+FFFD.** *Executed.*
- **Where:** `read.rs:511-516` converts one UTF-16 unit at a time.
- **Probe result:** typing 😀 into ReadConsoleA without LINE_INPUT, or into RAW_READ, returns `EF BF BD EF BF BD` instead of `F0 9F 98 80`.
- **Correction:** keep a high surrogate until its pair arrives.
- **Regression test:** this exact case.

**4. P2: Ctrl+Z processing on a Unicode read checks only the low byte.**
- **Where:** `read.rs:700`.
- **Probe result (executed):** ReadConsoleW with ProcessControlZ set, input `Ě\r` (U+011A), returns NumBytes 0. The same happens for any first character whose low byte is 0x1A, such as U+FF1A `：`.
- **Correction:** for Unicode reads, compare the first UTF-16 unit with 0x001A.
- **Regression test:** a core test with U+011A.

**5. P2: a Unicode GetConsoleInput is served the ANSI record cache.** *Executed.*
- **Where:** `read.rs:567-573`.
- **Probe result:** GetConsoleInputA of `é` with a count of 1, then GetConsoleInputW, returns a record with `ch` 0x00A9 (`©`).
- **Doc conflict:** this contradicts §7.4 ("each read empties them before refilling") and the module's own comment.
- **Correction:** clear `cached_records` and `cached_text` when the encoding or kind of read changes (conhost's `_switchReadingMode`, unverified).
- **Regression test:** this A-then-W sequence.

**6. P2: cooked echo sends typed control characters raw to the terminal.** *Executed.*
- **Where:** `cooked.rs:78-81`.
- **Probe results:** typing `a ^G ^N ^L b` echoes `61 07 0e 0c 62`. In VT-input cooked mode, the Up key and `ESC[2J` are echoed as live VT.
- **Impact:** echo changes the terminal's state. Ctrl+N switches its character set, and `ESC[2J` clears the screen. conhost shows `^G` (believed to be `WC_PRINTABLE_CONTROL_CHARS`, unverified).
- **Correction:** echo C0 characters other than TAB, CR and LF as `^X`.
- **Regression test:** an `expect vt` step in `tests/fixtures/synthetic-input.txt`.

**7. P2 coverage: the input-available event isn't tested on Windows.**
- **Missing:** the §7.2 Windows integration test (a Peek/ReadConsoleInput loop; at rest, the event is signalled exactly when records are queued) and the test for hang_up with a ReadConsole pending.
- **Untested path:** nothing exercises `Engine::set_input_available` (`runtime.rs`) at any layer.
- **Belongs in:** a Windows probe or an `own_pty.rs` test.

## Design question
- **Pastes over 4,096 characters lose data even with a reader waiting.** *Executed:* a 6,000-character paste into a waiting cooked read returns 4,096 units.
  - The engine takes 16 KiB per turn and stores the whole slice before serving any read. With the §6.1 cap of 4,096 records, oldest dropped, the head of the paste is lost.
  - Both limits are design decisions, but together they cut user pastes into cmd and PSReadLine. The input lane's backpressure could prevent this: take input only while the record queue has room.

## Optional improvements
- The §7.4 Ctrl test with a stalled worker (10,000 events) is only covered at queue level, by `a_full_ctrl_queue_drops_new_events`.
- When a terminal reply over 4 KiB is given up, its tail is read as typed text.

## Checks
| Check | Result |
|---|---|
| `cargo test -p rusty_conhost` (Linux, scratch copy of head) | 93 passed; `own_pty` 0 run (Windows-only) |
| `cargo clippy -p rusty_conhost --all-targets -D warnings` | clean, Linux target only |
| `python3 .github/scripts/changes.py check` | 539 fragment(s) ok |
| PR's `synthetic-input.txt` fixture replayed at base | red, so it guards the change |
| 8 core probes and 1 rusty_term_core probe (scratch only) | results as quoted above |

**Validation gaps:**
- I couldn't check conhost's source at `09beddc6`: GitHub was blocked. Confirming the parity claims needs a Windows ConPTY run of `conhost_probe` covering cooked echo of `^G`, Backspace across a wrap, Ctrl+Z on a W read, and an A-then-W GetConsoleInput.
- I didn't run the Windows tests (`interactive_cmd_runs_typed_lines`, `ctrl_c_stops_the_running_command_not_the_shell`) or Windows-target clippy.
- I haven't seen CI results for this head.
- For finding 4, it's unconfirmed whether kernelbase sets ProcessControlZ for ReadConsoleW.

**Verdict: changes required.**
