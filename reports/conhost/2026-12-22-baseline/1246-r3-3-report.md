<!-- conhost/1246-r3 run 3, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 436 s, 2104460 tokens, $1.84 -->

# Review of Rusty-Mill/rusty_mill PR 1246: changes required

**Verdict: changes required.** Both earlier findings are fixed. Two new P2 defects come from the fix itself: a design and code-comment claim the turn loop doesn't keep, and a new buffer the memory budget doesn't count.

- **Base:** `66f4bc38c8181fd669c58f8e34df385a6afa895e`
- **Reviewed head:** `615e082460958ae36fbe19aaf705bc6898e70f5c`. `git fetch origin pull/1246/head` returns that SHA. The new commit since the last review is `615e08246`.

## Earlier findings at this head

- **K1 (P1), all full read replies built before any is completed: fixed.**
  - `serve_reads` (`console/read.rs:449-478`) always tries the first read, then skips any read that would take the call's built reply data past `READ_REPLY_CAP`. Each read's capacity is also capped at 1 MiB (`read.rs:320-323`, `384-386`).
  - Effects are applied and freed after every `handle` call (`runtime.rs:654-661`, where `apply` → `Complete` → `complete`). So the 1 MiB limit holds per call even when one turn runs several handlers.
  - Progress is guaranteed: every turn that stops at the limit has already completed at least one read, and there are at most 64 waiting calls.
  - Hang-up clears the stopped-at-the-limit flag (`console.rs:592-593`).
  - Executed: with the limit check disabled in a scratch copy, both new tests fail.
- **K2 (P2), write boundaries lost when completed writes coalesce: fixed.**
  - Positions are counted from the start of the input lane. They only grow, and the lane is drained only through `take_input`, so `at - taken` is always at least 1 and can't underflow or go stale.
  - Traced from the source: at `8ec54b85` the first assertion of `a_write_ending_in_esc_stays_its_own_slice_when_writes_coalesce` would get all 6 bytes, so the test fails there. The test is `#[cfg(windows)]` and I couldn't run it.

## Blocking findings

### F1 (P2): reads still owed input don't hold back new input in the same turn

- **Where:** `runtime.rs:525` (the turn plan), `542` and `552`; `sched.rs:86`; `design.md:618`.
- **The claim:** the design row says a call that reaches the 1 MiB limit leaves the rest of the reads, which "the next turns serve … before taking new input". The comment in `sched.rs` says the same.
- **What the code does:** `Engine::turn` works out `plan.input` from `reads_ready()` before it handles `OutputDrained`. That handler calls `serve_reads` (`console.rs:555`), which can itself stop at the limit. The engine then takes a fresh input slice (up to 16 KiB) in the same turn (`runtime.rs:552`).
- **Trace (executed for the console core, traced from the source for the Windows-only runtime):** scratch probe `probe_drain_leaves_reads_owed_input`.
  - Six cooked reads prefilled with 8,192 units each, then four raw W reads with 1 MiB buffers.
  - Input of 6 × (Escape, Enter) plus 40 win32-input-mode `a` records with repeat count 65535.
  - After the input: 3 reads complete and `reads_ready()` is false, because the cooked reads' echo is waiting for the reader.
  - After one `Event::OutputDrained`: `reads_ready()` is true with 4 reads waiting, and `plan.input` was already decided.
- **Impact:** no limit breaks. A second probe found no extra dropped input compared with serving the reads first, and input stays in order, because `terminal_input` serves the owed reads before newer records. What breaks is the ordering the design and comment promise.
- **Fix:** before taking input, check `self.console.reads_ready()` again after the control handlers, for example `if plan.input > 0 && !self.console.reads_ready()`. Or plan in two steps in `sched`. Or correct the design row and comment.
- **Regression test:** a sched or runtime test in which `OutputDrained` stops at the limit and no input is taken that turn. It fails at the head.

### F2 (P2): the new `esc_ends` buffer isn't in the §7 memory budget

- **Where:** `runtime.rs:104-107` and `170-176`; `design.md:608` and `621`.
- **The gap:** one `u64` is stored per write that ends with ESC, up to one per queued byte. With the 64 KiB lane that is 65,536 × 8 B = 512 KiB.
- **Why it stays:** `VecDeque` keeps its capacity after draining, so that memory stays for the life of the console.
- **What the design says:** §7.4 lists "64 KiB of input lane" in the named-buffer total of 3.3 MiB, which "covers only these buffers". `esc_ends` isn't listed anywhere.
- **Trigger (traced from the source):** the engine stops taking input once the output queue passes 80 KiB, for example when the reader stalls. The terminal then makes 65,536 one-byte `write(b"\x1b")` calls before `write` blocks.
- **Fix:** shrink the storage, for example a bitmap alongside the lane (8 KiB) or `u32` offsets, or block `write` once a set number of entries is reached. Count it in §7.4 either way.
- **Regression test:** a Windows runtime test that fills the lane with single-ESC writes and checks the `esc_ends` footprint against the documented bound.

## Design questions

- **Peeks that return nothing while reads are owed input** (`read.rs:325`). While reads are still owed queued input, `GetConsoleInput` with `READ_NOWAIT` returns 0 records, yet `GetNumberOfInputEvents` reports N. This can last a whole turn, so packets that arrive in between see it.
  - The same was already true while a cooked read's echo was held, but §5–§7 don't record it.
  - Conhost under ConPTY, as I recall without the source to cite, serves every waiting reader when input arrives, so it never has this window.
  - The trigger is more than 1 MiB of read replies in one call, which only happens with repeat-count records, so the client exposure looks theoretical. .NET `Console.KeyAvailable` and PSReadLine do peek.

## Optional improvements

- `one_call_builds_at_most_one_reply_budget_and_the_rest_follows` loops `while h.c.reads_ready()` with no iteration limit. A regression that never clears the flag would hang the test instead of failing it.
- A reply held in `self.reply` from the end of one turn is still alive during the next turn's handlers, which can build up to 1 MiB more.
  - The pending-data path (`read.rs:402`) answers even while reads are owed input, and can return about 64 KiB.
  - So the §7.4 phrase "one 1 MiB read reply" is understated by about that much. This is traced from the source and small, so I haven't graded it as a defect.

## Checks run

- **`cargo test -p rusty_conhost`** (Linux, with `CARGO_TARGET_DIR` under `$TMPDIR`): 107 passed, 0 failed. The `own_pty` integration tests had 0 tests on this platform.
- **`cargo clippy -p rusty_conhost --all-targets -- -D warnings`** (Linux): clean. The `runtime` module is `#[cfg(windows)]`, so it wasn't compiled or linted.
- **`python3 .github/scripts/changes.py check`:** 539 fragments ok.
- **Mutation tests** (scratch copy only):
  - Limit check in `serve_reads` disabled: both new K1 tests fail.
  - `!v.reads_ready` input gate in `sched` removed: `reads_owed_input_are_served_before_new_input_and_after_control` fails.
- **New tests at the base SHA:** they use `Event::ServeReads` and `reads_ready()`, which don't exist at base, so they can't compile there. The mutations above were used instead.
- **Probes:** `probe_drain_leaves_reads_owed_input` (supports F1), and the input-drop comparison (no extra drops).
- **Reviewed tree:** not modified. All edits were in `$TMPDIR/scratch`.

## Validation gaps

- **Windows-only code wasn't compiled or run** (no Windows target is installed): `runtime.rs`, including the K2 test and the turn-order code behind F1, and `own_pty.rs`. CI results for this head weren't checked.
- **No conhost citations:** cloning microsoft/terminal was refused by the network proxy ("user denied" for github.com). So none of the console APIs in the diff has a cited `path:line` conhost answer. That covers reader wake-up and peek in `inputBuffer.cpp` and `readDataRaw.cpp`, and how the input state machine treats a trailing ESC. The parity points rest on recall, which falls short of the required cited answers.
- **Proposed Windows probe** (`conhost_probe`, under ConPTY):
  - Write `ESC` and then `x` to the pseudo console input, once as two writes with a delay and once as a single write. Compare the `ReadConsoleInputW` records.
  - Call `PeekConsoleInputW` while a large-buffer `ReadConsoleW` is waiting and input arrives.
