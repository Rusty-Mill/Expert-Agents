<!-- conhost/1246-r3 run 4, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 273 s, 1186828 tokens, $1.23 -->

# Review of Rusty-Mill/rusty_mill PR 1246 at head 615e0824: changes required

The two earlier findings are fixed at this head. Two new P2 defects remain, so the verdict is **changes required**.

- **Repository:** Rusty-Mill/rusty_mill, PR **1246**
- **Base:** `66f4bc38c8181fd669c58f8e34df385a6afa895e`
- **Head reviewed:** `615e082460958ae36fbe19aaf705bc6898e70f5c`. `git fetch origin pull/1246/head` returned exactly this SHA.
- **Scope:** the whole diff from base to head, with extra attention to the new commit since the last review (8ec54b85 → 615e0824).

## Earlier findings, re-checked

**K1 (P1), all full read replies built before any is completed: fixed.**
- Each read's capacity is now capped at `READ_REPLY_CAP` of 1 MiB (`console/read.rs:320-323` and `384-386`).
- `serve_reads` (`read.rs:449-478`) stops once `built > 0 && built + r.capacity > READ_REPLY_CAP`. Each `handle` call's effects are applied before the next call starts (`runtime.rs:655-660`), so one call can never hold more than 1 MiB of replies.
- Every cut comes after at least one completed read, so `ServeReads` always makes progress. There are at most 64 waiting reads, so this takes at most 64 turns, with no busy spin.
- `close` clears `reads_cut` (`console.rs:592-593`).
- **Executed:** I added the same scenario to the prior head 8ec54b85 (8 raw reads declaring `u32::MAX-64`, then 513 records with repeat count 65535). It fails there: one `Event::Input` call built **67,238,910 B**, against the 1,048,576 B cap. The new test `one_call_builds_at_most_one_reply_budget_and_the_rest_follows` passes at head.

**K2 (P2), write boundaries lost when completed writes coalesce: fixed.**
- `write` records where each write ending in ESC ended (`runtime.rs:172-176`). `take_input` cuts its slice at the first such point (`runtime.rs:264-280`).
- The invariant `esc_ends.front() > taken` holds. Each entry is pushed with `input.len() ≥ 1`, and only the front entry can cut. Nothing else in the code drains `lanes.input`, so `at - lanes.taken` cannot underflow.
- **Executed on a standalone copy of the logic:** 2,000 random runs of 200 mixed writes and takes each. Every write that ended in ESC ended a slice that reported `end = true`.
- **Source-traced:** the `runtime` module is `#[cfg(windows)]`, so I could not run its new test here. At 8ec54b85, `take_input(16)` returns all 5 bytes as one slice, so the test's first assertion fails there and the test does guard the fix.

## Blocking findings

### F1 (P2): the new ESC-end list can hold 512 KiB that the §7.4 memory caps don't count
- **Where:** `crates/libs/ui/rusty_conhost/src/runtime.rs:101-107` and `172-176`.
- **Trigger:** the terminal makes many writes that each end in ESC (for example Escape on auto-repeat, one write per key) while the engine isn't taking input. That happens when output is past 80 KiB or `reads_ready` is set.
- **What goes wrong (executed on a copy of `write`/`take_input`):**
  - The lane fills to its 64 KiB cap: 65,536 single-ESC writes.
  - That leaves 65,536 `u64` entries in `esc_ends`, a capacity of 65,536 × 8 = **524,288 B**. That is 8 times the 64 KiB lane.
  - `VecDeque` never shrinks, so the allocation stays for the console's lifetime.
- **Why it's a defect:** the design (`design.md:621`) says the named buffers total at most 2,400 KiB and lists the input lane as 64 KiB. Nothing in §7.4 counts this structure. The code comment says "at most one per queued byte" but no cap or doc entry covers it.
- **Fix:** store the marks compactly, for example one bit per lane byte (8 KiB) or `u16` offsets between marks (128 KiB), and release the capacity once the list is empty. Then add the structure and its bound to the §7.4 table and the 2,400 KiB total. Recording 512 KiB in the docs instead is the minimum fix.
- **Regression test:** a `Shared` test that fills the lane with single-ESC writes and asserts the marks' footprint is within the documented bound. It is Windows-only unless the lane moves into a portable module.

### F2 (P2): the §7.2 turn loop in the design no longer matches the engine
- **Where:** `docs/projects/term/conhost/design.md:534-545` (loop steps) and the "Bounded turn length" bullet just below.
- **What the doc says:**
  - Step 4 takes up to 16 KiB of input whenever output is ≤ 80 KiB.
  - `until = now` only when steps 2–4 left work.
  - A turn is one packet plus 16 KiB of input plus the control lane.
- **What the code does (source-traced):**
  - `sched::turn` (`sched.rs:86-99`) adds a `serve_reads` step. It also takes no input while `reads_ready` is set and polls because of it.
  - `Engine::turn` (`runtime.rs:549-551`) handles `ServeReads` after child exit and before input. That step can build up to 1 MiB of replies, and `OutputDrained` can build another 1 MiB in its own `handle` call.
  - `take_input` now ends slices early at ESC ends.
- Only the §7.4 table row was updated, so the design now disagrees with the code.
- **Fix:** add the `ServeReads` step, the input gate and the ESC cut to the loop. Restate the bounded-turn claim to include up to 1 MiB of reply building per `handle` call.
- **Regression test:** `sched::tests::reads_owed_input_are_served_before_new_input_and_after_control` already covers the code side. This fix is docs only.

## Design questions
None.

## Optional improvements
- **Peek during a cut:** while `reads_cut` or `echo_held` is set, a `PeekConsoleInput` (NOWAIT|NOREMOVE) returns 0 records (`read.rs:325`), even though GetNumberOfInputEvents returns N and the input-available event is signalled. A peek removes nothing, so it could return the queued records without breaking the order of the reads ahead of it.
- **Capacity check is conservative:** the budget compares against each read's declared capacity, so a 1 MiB read is always cut after a 10-byte one, even when little input is queued. This costs one extra turn and is not wrong.

## Checks run
- `cargo test -p rusty_conhost` at head (Linux, `CARGO_TARGET_DIR` set to scratch space): **107 passed, 0 failed**. `own_pty` ran 0 tests on Linux.
- `cargo clippy -p rusty_conhost --all-targets -- -D warnings`: **clean**.
- `python3 .github/scripts/changes.py check`: **"539 fragment(s) ok"**.
- K1 probe at 8ec54b85: **fails as expected** (67,238,910 B built in one call).
- Standalone copy of the lane logic: **2,000 random runs passed**; 524,288 B footprint measured.

## Validation gaps
- **Windows-only tests not run:** the `runtime` module tests (including `a_write_ending_in_esc_stays_its_own_slice_when_writes_coalesce`) and the `tests/own_pty.rs` interactive tests are `cfg(windows)`. I have not seen CI results for this head.
- **No conhost source citations:** cloning microsoft/terminal at `09beddc6` was blocked by the sandbox network policy (github.com was denied). So I cite no conhost source for GetConsoleInput or ReadConsole in this re-review, and I could not settle whether conhost's `GetConsoleInputImpl` returns queued records to a peek while other reads are waiting. To settle it, add a Windows probe to `examples/conhost_probe.rs`: two clients with 1 MiB `ReadConsoleW` buffers waiting, a win32-input-mode input with a repeat count large enough to set `reads_cut`, then a third client's `PeekConsoleInput`. Compare that against ConPTY.

## Verdict: **changes required**
K1 and K2 are fixed. F1 (P2: the ESC-end list holds memory the caps don't count) and F2 (P2: the design's turn loop no longer matches the engine) block.
