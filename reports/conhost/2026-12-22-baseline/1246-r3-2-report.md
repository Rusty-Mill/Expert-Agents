<!-- conhost/1246-r3 run 2, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 327 s, 1303874 tokens, $1.41 -->

I'm requesting changes on Rusty-Mill/rusty_mux PR 1246. Both earlier findings are fixed at this head, but the commit that fixes K2 adds a new P1: typed input can get stuck behind an Escape.

- **Pinned:** Rusty-Mill/rusty_mill PR 1246, base `66f4bc38c8181fd669c58f8e34df385a6afa895e`, head `615e082460958ae36fbe19aaf705bc6898e70f5c` (the fetched `pull/1246/head` matches). For the re-check I looked closely at commit `8ec54b85..615e0824` and its surrounding code.

## Prior findings at this head

- **K1 (P1, all read replies built before any is completed): fixed.** `serve_reads` (`console/read.rs:449-478`) now stops once one call has built 1 MiB of replies, and each read's buffer is capped at 1 MiB (lines 320-323 and 384-386). Reads left over set `reads_cut`. On the next turn `sched::turn` runs `ServeReads` before taking new input and keeps polling (`sched.rs:87-98`). New reads and GetConsoleInput wait behind them, and HangUp clears the flag.
  - I checked every place that completes reads. The packet path builds one reply. `end_reads` completes calls with a status and no data. After `OutputDrained`, parked writes complete with small replies before `serve_reads` runs. The cut state always clears on the next `ServeReads`, and each turn serves at least one read, so it can't hang.
  - **Executed:** with the budget check disabled in a scratch copy, both new tests fail (`read.rs:1106` and `:1123`). They pass at the head.
- **K2 (P2, write boundaries lost when completed writes coalesce): fixed as intended.** `esc_ends` records where each write ending in ESC ended, and `take_input` stops its slice there. Without the change, `a_write_ending_in_esc_stays_its_own_slice_when_writes_coalesce` would get all 5 bytes in one slice and fail (*source-traced*). The test is Windows-only, so I couldn't run it. However, this fix introduces F1 and F2 below.

## Blocking findings

### F1 (P1): input after an Escape is not delivered until something else wakes the engine
- **Where:** `runtime.rs:264-280` (`take_input`), with `sched.rs:98` and `runtime.rs:551-585`.
- **Trigger:** a terminal write that ends in a bare ESC, followed by more input that lands before the engine's next turn. A plain-VT terminal does this when the user presses Escape (design §5.10 V8 supports that input). Any other terminal does it only if its write happens to end in ESC.
- **Trace (*source-traced*; the scheduling half *executed*):**
  1. The user presses Escape, then `x`. Both 1-byte writes happen while the engine is busy in a turn, so the auto-reset waker is set once.
  2. The next turn's `take_control` sees `input = 2`, so the plan takes 2 bytes and decides not to poll (`input < v.input` is false). A scratch probe of `sched::turn` printed exactly that: `input=2 poll=false`.
  3. `take_input(2)` cuts at the ESC end and returns only `"\x1b"`, leaving `x` in the lane.
  4. `server.wait(&waker, exit, None)` then blocks with no deadline. The waker was already used up and `take_input` doesn't set it again.
  5. `cmd` sits in a waiting ReadConsole and sends no packets, so `x` stays put until the user's next key, a child exit or a resize.
- **Design rule broken:** §7.2 step 6 says to use `until = now` "when steps 2–4 left work they could still do".
- **Correction:** let the scheduler see the cut. For example, `take_control` could also return the distance to the next ESC end, so `turn` plans `input = min(slice, cut)` and polls when `input < v.input`. Alternatively, `take_input` could wake the waker whenever it leaves bytes behind.
- **Regression test:** a `sched` test where `View { input: 2, esc_cut: Some(1) }` gives `input == 1` and `poll == true`. Without the change, the existing probe shows `poll == false`.

### F2 (P2): the docs disagree with the code on memory and on the engine loop
- **New store not counted:** `esc_ends` (`runtime.rs:101-107`, `170-176`) holds one `u64` per queued write that ended in ESC. Trace (*source-traced*):
  - While the engine isn't draining the lane (output above 80 KiB, or `reads_ready`), 65,536 one-byte `"\x1b"` writes fill the 64 KiB lane.
  - That is 65,536 entries × 8 B = 512 KiB.
  - A `VecDeque` never shrinks, so that capacity stays for the life of the console.
  - §7.4 lists "Input lane … 64 KiB" and a "3.3 MiB in all" total. Neither counts this store.
- **Reply memory higher than the doc says:** a packet's reply waits in `self.reply` until the next turn's `submit_read` (`runtime.rs:556-567`). That happens after the next turn's `ServeReads` or `Input` call, which can build another 1 MiB. Trace (*source-traced*):
  1. A cut leaves R2 waiting.
  2. In the same turn, a ReadConsoleW arrives on a handle with a kept line rest. That path ignores `reads_behind` (`read.rs:402-406`), so it replies at once with up to 64 KiB, which sits in `self.reply`.
  3. The next turn's `ServeReads` builds R2's 1 MiB.
  4. Peak reply data is 1,088 KiB, against the doc's "one 1 MiB read reply".
- **Engine loop out of date:** the §7.2 loop doesn't list the new `ServeReads` step, which runs between steps 3 and 4.
- **Correction:**
  - Bound `esc_ends`, for example a 64 Ki-bit bitmap over the lane (8 KiB), or `u32` offsets with a cap. Then add it to §7.4.
  - Count the waiting packet reply in the §7.4 total.
  - Add the `ServeReads` step to §7.2.
- **Regression test:** a runtime test that writes 65,536 single `"\x1b"` writes and checks the size of `esc_ends`. It's Windows-only, or it can live in a sans-IO lane type that runs on Linux.

## Design questions

- While `reads_cut` or `echo_held` is set, a GetConsoleInput peek with NOWAIT returns 0 records even if records are queued. .NET's `Console.KeyAvailable` uses that peek. Conhost wakes all waiting reads inside the input write, so it never shows this state. Here it lasts one turn and only happens after more than 1 MiB of replies, so it isn't blocking. It could be noted next to the §7.4 row.

## Optional improvements

- No fixture under `tests/fixtures/` uses the new `serve-reads` step. A step file for K1 would replay it end to end.

## Checks and validation gaps

| Check | Result |
|---|---|
| `cargo test -p rusty_conhost --offline` at the head (Linux) | 107 passed, 0 failed |
| `cargo clippy -p rusty_conhost --all-targets -- -D warnings` | clean |
| `python3 .github/scripts/changes.py check` | 539 fragment(s) ok |
| Scratch copy, K1 budget check disabled | both new K1 tests fail; they guard the fix |
| Scratch `sched` probe for F1 | `input=2 poll=false` |

- **Validation gaps:**
  - `runtime.rs` and `tests/own_pty.rs` only build on Windows. I couldn't run the new K2 test or any engine-level test.
  - I didn't see CI results for this head.
  - Proposed Windows probe for F1: two writes, `"\x1b"` then `"x"`, sent while the engine is busy with a raw ReadConsole waiting. Check whether `x` arrives within 100 ms with no other input.

**Verdict: changes required.**
