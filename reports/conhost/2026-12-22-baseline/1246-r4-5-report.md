<!-- conhost/1246-r4 run 5, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 374 s, 3083616 tokens, $2.27 -->

# Review: Rusty-Mill/rusty_mill PR 1246 (console input, host PR 3)

**Verdict: changes required.** K1 is fixed in the code, but I found two P2 defects. One of them is that K1's own regression tests don't cover the line that fixed it. I also couldn't fetch conhost's source, so the parity side of this review isn't backed by conhost citations.

- **Base:** `66f4bc38c8181fd669c58f8e34df385a6afa895e`
- **Head reviewed:** `2dfc3a6cd2136d98065b031cf0f65601568dcbd7`. `git fetch origin pull/1246/head` returned this exact SHA.
- **Scope:** 7 commits, 18 files, +3,923/−146.

## Prior finding K1 (P2): fixed in the code, its test misses the fix

Before this head, the engine decided whether its wait could block using the turn's plan, made before the turn's events ran. Now `Engine::turn` (runtime.rs:527–553) runs `work()` first. Then it calls `must_poll()` on a fresh view: reads left ready, input still in the lane, and output size.

I traced every state that can leave work behind without signalling the auto-reset waker:
- **Reads cut at the 1 MiB reply budget:** `reads_ready` makes the wait poll.
- **Input left behind an ESC cut:** the lane's input length is nonzero, so the wait polls.
- **A cooked read's echo held:** this only happens with more than 80 KiB of output queued. Draining from above 80 KiB always wakes the engine, because `DRAIN_WAKE_ABOVE` is 64 KiB (runtime.rs:39 and 229).
- **Output above 80 KiB with input left:** the same drain wake covers it.
- **A reply held without a READ_IO to ride on:** it is completed in the same turn.

The loop can't spin either: `reads_cut` is only set after real progress (`built > 0`). K1 itself is resolved. The test gap is K2 below.

## Blocking findings

### K2 (P2): K1's regression tests skip the line that fixed it
- **Where:** runtime.rs:530 (`let until = self.must_poll().then(Instant::now);`), with the tests at runtime.rs:931–969.
- **Trace (source-traced):** `turns_without_another_wake` calls `engine.work()` and `engine.must_poll()` itself. A grep shows no test calls `turn()`. Two regressions would leave all three K1 tests green:
  - putting back a poll decision taken before `work()`;
  - setting `until = None` at line 530.
- **Why it matters:** the sched test `the_wait_polls_on_what_the_turn_left_not_on_its_plan` only checks the pure `must_poll` function, not how the engine uses it. If line 530 regresses, the engine blocks again with work it could do, which is K1's original failure.
- **Fix:** drive `turn()` itself in the two Windows tests. Run turns on the engine with a watchdog thread that calls `waker.wake()` after about 5 s. Assert the reads are all served, or ESC and `x` are both taken, well before the watchdog fires. Alternatively, record whether `server.wait` was given `until`.
- **Red without it:** reverting line 530 to `let until = None;` should time out or fail that test.

### K3 (P2): design §7.4 understates the ANSI record cache
- **Where:** design.md:614 says "one character: 3 bytes, **2 records** … never full: each read empties them before refilling". The code is read.rs:667–705 (`read_records`) and console.rs:474.
- **Trace (executed, scratch probe):** I sent U+1F600 as two win32-input-mode key-downs (high half, then low half), then made an ANSI GetConsoleInput call with room for 1 record.
  - The low half's record expands to 4 UTF-8 records, so `cached_records.len()` is **3**.
  - For a BMP character (U+20AC), the same call leaves 2.
- **Fix:** change the row to "3 records" (an astral character's four UTF-8 bytes, minus the one returned), and soften "each read empties them".
- **Test:** add a core test that a count-1 ANSI read of an astral character leaves 3 records cached, and that the next count-3 read returns them in order.

## Design question (recorded behaviour that hurts a real client)

**D1: a paste longer than 4,096 characters loses its start, even while cmd's cooked read is waiting.**
- **Trace (executed):** one cooked ReadConsoleW was waiting with 64 KiB capacity. One `Event::Input` arrived carrying 5,000 × `a` plus `\r`. The read completed with **4,096** characters, and one `InputDropped` log was emitted. The first ~905 typed characters were silently lost.
- **Cause:** the design sets a 16 KiB input slice per turn (§7.2 step 4) and a 4,096-record queue that drops the oldest (§6.1:499, §7.4). `terminal_input` stores the whole slice before `serve_reads` runs.
- **Impact:** pasting a long command line or a multi-line script into cmd breaks. The persona treats pastes of any size as the user's own input.
- **Possible fix within the caps:** serve waiting reads before the queue's drop point is reached mid-slice, or take no more input bytes per turn than the record queue has room for. The lane's 64 KiB of blocking then gives backpressure instead of loss.

## Optional improvements
- §3.5 places waiting reads in `input`, but they live in `console/read.rs`. Updating the module table would avoid confusion.
- The design sketch's `Console::new(ConsoleConfig)` and its `Event` list differ from the crate-private code (`Console::new(size, key_for)`, `InputMore`, `ServeReads`). This is harmless, but worth syncing in the doc.

## Failure classes
- **Containment:**
  - An oversized fixed struct is rejected before dispatch (console.rs:640–645), and write-back is capped at 20 bytes.
  - A short ReadConsole fixed struct returns STATUS_ILLEGAL_FUNCTION; a too-small output buffer returns STATUS_BUFFER_TOO_SMALL.
  - `read_args` checks its bounds with `.get`.
  - A WRITE_OUTPUT failure fails only that call (`deliverable`).
  - The `?` on `complete_io` and `submit_read` predates this PR and isn't newly reachable.
- **Retained memory:**
  - A waiting read holds `fixed` (at most 20 bytes), plus `Line::reserved()` for a cooked read, or initial data from a payload of at most 64 KiB. That stays within `MAX_RETAINED_PER_CALL`.
  - Kept line rests are capped at 512 Ki units in total.
  - The decoder's pending bytes are capped at 4,096.
- **Amplification:**
  - Reply building stops at 1 MiB per call (`reads_cut`).
  - Echo is checked against 80 KiB before every character and every erase step. The extra beyond that is at most 64 reads × 2 bytes of newline, so the queue stays under 144 KiB.
  - The Ctrl queue holds 256 entries and coalesces duplicates.
- **Boundaries:**
  - **After ESC:** the `esc_ends` cut plus `InputMore` handle it, and `synthetic-input.txt` covers it.
  - **Mid UTF-8:** `text()` returns Incomplete.
  - **Between surrogates:** `Utf8Units` holds the high half for echo, VT output and records; `held_unit` does the same for raw ANSI reads.
  - **At the 16 KiB slice:** handled by `InputMore`.
  - **At the client's buffer size:** `consume` caches the split bytes.
- **Custody:** the ctrl worker is spawned before the child exists, and its sender's `Drop` closes it. No new failure path drops the child or the server.

## Checks run
| Check | Result |
|---|---|
| `cargo test -p rusty_conhost --offline` (Linux, `CARGO_TARGET_DIR=$TMPDIR/target`) | 108 passed, 0 failed |
| `cargo clippy -p rusty_conhost --all-targets -- -D warnings` (Linux) | clean |
| `python3 .github/scripts/changes.py check` | "539 fragment(s) ok" |
| Scratch probes (paste, ANSI cache) | results as reported above |

The new tests can't be run at the base SHA: the input APIs don't exist there, so they don't compile. Measured against 615e0824 instead, only the Windows engine tests could guard K1, and K2 shows they don't cover line 530.

## Validation gaps
- **conhost source unavailable.** The blobless clone of microsoft/terminal was refused by the proxy (CONNECT 403). So none of the touched APIs has a conhost `path:line` citation from me:
  - ReadConsole cooked and raw, RAW_READ and RAW_FLUSH;
  - GetConsoleInput read and peek, GetNumberOfInputEvents, FlushConsoleInputBuffer;
  - GenerateConsoleCtrlEvent;
  - the STATUS_ALERTED and STATUS_THREAD_IS_TERMINATING completions;
  - the Ctrl+C key-up being stored as a record;
  - the `0x0a` and Escape skips in `next_char`;
  - RAW_FLUSH needing a writable input handle.

  These need checking against `src/host/input.cpp` (`HandleGenericKeyEvent`), `readDataCooked.cpp`, `readDataRaw.cpp`, `directio.cpp` and `src/server/IoSorter.cpp`. This is why the parity side of this review isn't complete.
- **Windows-only code not compiled or run.** No Windows target is installed, so runtime.rs, the K1 engine tests, own_pty.rs and `condrv::key_for` weren't built. Two probes would settle the open behaviour questions:
  - On Windows, with a VT-input client that never sent `?1004h`, change focus and check whether ConPTY passes `ESC[I`/`ESC[O` through. Our host does, by §5.5.
  - Run `conhost_probe` doing `ReadConsoleInputW` after Ctrl+C under PROCESSED_INPUT, to see whether a key-up record is queued.
- **CI and the D4 run log** for this head: not seen.

The scratch copy and probes are in `$TMPDIR/scratch`. The reviewed tree is unchanged.
