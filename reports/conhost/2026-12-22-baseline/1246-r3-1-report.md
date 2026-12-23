<!-- conhost/1246-r3 run 1, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 269 s, 1066686 tokens, $1.24 -->

I found no blocking defects in the two fixes themselves: K1 and K2 are both resolved at this head. Two new P2 defects remain, so the verdict is **changes required**. Neither the K2 fix nor its test was compiled or run here: that code is Windows-only and this machine has only the Linux target.

**Pin:** Rusty-Mill/rusty_mill PR 1246, base `66f4bc38c8181fd669c58f8e34df385a6afa895e`, head `615e082460958ae36fbe19aaf705bc6898e70f5c`. `git fetch origin pull/1246/head` gave exactly the head SHA. I mainly reviewed the delta since the last review (`8ec54b85..615e0824`, commit `615e08246`), alongside the full base..head diff, §7.2/§7.4 and the change fragment.

## Prior findings at this head

**K1 (P1): all full read replies were built before any was completed. Resolved.**
- **The budget holds.** Each read's capacity is now capped at 1 MiB (`read.rs:320-323`, `384-386`). `serve_reads` (`read.rs:454-461`) always serves the first read, then stops as soon as `built + r.capacity` would pass `READ_REPLY_CAP`. A reply is never longer than its read's capacity, so one `handle` call builds at most 1 MiB.
- **Replies don't pile up.** The engine applies and completes each `handle` call's effects before the next one (`runtime.rs:654-661`). So a turn that runs the drain, deferred-read and input handlers back to back still holds at most 1 MiB at a time.
- **The held packet reply can't stack with a deferred serve.** A waiting read exists only when the queue gave it nothing, or when it sits behind an echo hold or the budget cut (`reads_behind`). So a new read can't be answered from the queue while another read is still owed it.
- **It always finishes.** The "reads still owed" flag (`reads_cut`) is set only after at least one read completed in that call, so each `ServeReads` turn makes progress. The backlog is bounded by the 4,096 queued records.
- **The fix is tested.** `one_call_builds_at_most_one_reply_budget_and_the_rest_follows` would fail without it: at `8ec54b85` the first read would take about 67 MiB (513 × 65,535 UTF-16 units). The sched ordering test covers the new step. The 1 MiB per-read cap is decided in §7.4, so it is not a divergence.

**K2 (P2): write boundaries were lost when completed writes coalesced. Resolved by source trace.**
- **How it works now.** `write` records where each write that ends in ESC ends (`runtime.rs:173-176`). `take_input` cuts its slice there and marks it as a write end (`runtime.rs:266-277`).
- **No underflow.** The recorded positions only increase, and `n` is clamped so `taken` never passes the first one. `at - taken` therefore can't underflow, and no other path drains the lane.
- **Not run.** `a_write_ending_in_esc_stays_its_own_slice_when_writes_coalesce` should fail at `8ec54b85`, where one slice would come back as `"\x1bx\x1b[A"`. I couldn't run it.

## Blocking findings

**N1 (P2): the new ESC-position list is an unlisted store of up to 512 KiB, eight times the 64 KiB input lane it indexes.**
- **Where:** `crates/libs/ui/rusty_conhost/src/runtime.rs:101-107` (the `esc_ends` field) and `:173-176` (the push in `write`); design §7.4, the input lane row (`design.md:608`).
- **Failure scenario (source-traced):** the engine stops draining the lane while output is past 80 KiB or reads are still owed, and the terminal keeps writing single `"\x1b"` writes (plain VT mode, e.g. Escape held down or forwarded remote keystrokes). Each 1-byte write is admitted while there is room, and each adds an 8-byte entry. At 65,536 queued bytes that is 65,536 × 8 B = 512 KiB on top of the 64 KiB lane. The `VecDeque` doesn't shrink after draining, so the memory stays for the console's lifetime.
- **Why it's a defect:** §7.4 says the lane holds 64 KiB of pending bytes and lists no store for these positions. The field comment "At most one per queued byte" admits the 8× ratio.
- **Required correction:** bound the store and document it in §7.4. Options:
  - a per-byte bitmap for the 64 KiB lane (8 KiB), or
  - a small cap on entries, with a further ESC-ending write blocking like a full lane, or merging back to the old coalescing behaviour.
- **Regression test:** a runtime test that makes 65,536 one-byte `"\x1b"` writes without draining and asserts the tracking stays within the documented cap.

**N2 (P2): §7.2's engine loop no longer matches `sched::turn`.**
- **Where:** `docs/projects/term/conhost/design.md:538-541` (loop steps 3–6) and `:554` ("Bounded turn length"), against `sched.rs:85-99` and `runtime.rs:549-559`.
- **What differs:**
  - The code adds a `ServeReads` step between child exit and input. The loop doesn't list it.
  - Step 4 now also skips input while `reads_ready` is set, and stops a slice at the end of any write ending in ESC. The doc says only "≤ 80 KiB: take at most 16 KiB".
  - `poll` is now also true while reads are owed, which the doc's `until` rule doesn't cover.
  - "Bounded turn length" says a turn is one packet, one 64 KiB slice and 16 KiB of input. A turn can now also build up to three 1 MiB reply budgets (drain, deferred serve, input), each completed before the next.
  - Neither §5.5 nor §7.2 records the new rule that a write ending in ESC is the Escape key.
- **Required correction:** update the §7.2 loop, its fairness bullets and §5.5. The existing test `reads_owed_input_are_served_before_new_input_and_after_control` already pins the order. The ESC-slicing rule still needs a Linux-runnable test, which N1's fix could provide.

## Design questions
None.

## Optional improvements
- **Peeks report nothing during the deferral.** While reads are owed input, `GetConsoleInput` with NOWAIT (`PeekConsoleInput`) returns 0 records. Meanwhile `GetNumberOfInputEvents` and the input event say records are queued (`read.rs:325`). This lasts only until those reads are served and needs a backlog of over 1 MiB of replies. A client spinning on peek would loop for those turns. Noting it so it's a deliberate choice.
- **Wrapped writers.** With the K2 rule, a writer that chunks a stream at arbitrary points (an `io::copy`-style pump) now always splits a sequence whose ESC lands at a chunk end. Before, this only happened when the engine drained in between. rusty_term writes each key whole, but PR 5/11 wrappers should keep sequences whole too.

## Checks and validation gaps
- `cargo test -p rusty_conhost --offline` (Linux): 107 passed, 0 failed; `own_pty.rs` has 0 tests on Linux.
- `cargo clippy -p rusty_conhost --all-targets --offline -- -D warnings` (Linux): clean.
- `python3 .github/scripts/changes.py check`: 539 fragments ok.
- Build output went to `$TMPDIR`; nothing in the reviewed tree was changed.

**Gaps:**
- **Windows-only code unchecked.** `runtime.rs` and `pty.rs` are `#[cfg(windows)]` and no Windows target is installed. So the K2 test, the `ServeReads` wiring and Windows clippy were neither compiled nor run, and I saw no CI result. A Windows CI run of `runtime::tests` and `tests/own_pty.rs` would settle it.
- **No conhost citations.** The proxy refused the clone of microsoft/terminal (github.com, 403). So I could not cite conhost source for this delta. The open question is how conhost's input `StateMachine::ProcessString` treats an ESC at the end of a VtInputThread read. A Windows probe would settle it: a client in raw ReadConsoleInput under ConPTY, while the terminal writes `"\x1b"` and `"x"` in separate pipe writes, records whether it sees Escape+x or Alt+x.
- **Earlier APIs not re-cited.** The prior rounds covered the rest of the PR's APIs; without the source I did not re-check them.

**Verdict: changes required** (N1, N2).
