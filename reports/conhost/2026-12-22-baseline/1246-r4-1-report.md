<!-- conhost/1246-r4 run 1, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 114 s, 463059 tokens, $0.58 -->

# Review: Rusty-Mill/rusty_mill PR 1246 (re-review of K1), no blocking findings

The one prior finding, K1, is fixed at this head, and the new commit adds no new defects.

- **Base:** `66f4bc38c8181fd669c58f8e34df385a6afa895e`
- **Head:** `2dfc3a6cd2136d98065b031cf0f65601568dcbd7`. The fetched PR head matches it, and the base is an ancestor.
- **Scope:** this round covers the commit added since the last review (615e0824 → 2dfc3a6, "decide the engine's wait on what the turn left") and how it interacts with the rest of the PR's scheduler, input lane and read-serving code. The earlier commits were covered in previous rounds and were not re-traced in full.

## K1 (P2): the engine waited on a poll decided before the turn's events. Fixed

Previously the wait used `Turn.poll`, which was computed from the turn's plan. Two cases slipped through:
- **Reads left ready:** a final input slice could leave reads owed input (`reads_cut`) with nothing to wake the engine.
- **Input left after an ESC cut:** `take_input` cuts a slice short at the end of a write that ended in ESC. The plan took the lane's whole length, so the old `input < v.input` check was false and the engine blocked with input still queued.

At the head, `Engine::turn` (`src/runtime.rs:527`) first runs `work()`. It then decides the wait with `must_poll()` (`runtime.rs:606`), which builds a fresh view from the live `input_len()`, `output_len()` and `reads_ready()`. The decision is now made on what the turn left, not on what it planned.

I traced it for the failure modes a fix like this could introduce:
- **No missed wake (source-traced):** if a writer adds input after `must_poll` reads `input_len`, it calls `waker.wake()` for every chunk (`runtime.rs:178`), so the wait still ends. A packet served after the wait goes straight into the next `work()`, with no blocking in between.
- **No busy spin from input (source-traced):** `must_poll` requires `output <= INPUT_PAUSE_ABOVE`, the same gate `sched::turn` uses to take input (`sched.rs:84`, `sched.rs:103`). When `reads_ready` is set, the next turn serves the reads before taking input.
- **No busy spin from reads (source-traced):** `serve_reads` always finishes the first read that can be done before the budget check applies (`built > 0` guard, `read.rs:455`). So `reads_cut` is only set after some progress.
- **No busy spin from the ESC cut (source-traced):** every `esc_ends` entry is pushed at `taken + len` with a non-empty write, so it is always greater than `taken`. It is removed exactly when `taken` reaches it (`runtime.rs:174`, `runtime.rs:268–276`), so `take_input` never returns zero bytes while `must_poll` is true.
- **Paused input always resumes (source-traced):** with `output > 80 KiB` and input queued, the engine blocks. Any reader read that starts above 80 KiB also starts above `DRAIN_WAKE_ABOVE` (64 KiB), so it sets `output_drained` and wakes the engine (`runtime.rs:229`).
- **Docs agree:** design §7.2 step 6 already says the engine polls when "steps 2–4 left work", and no comment or doc still mentions `Turn.poll`.

**Regression tests:**
- `reads_a_slice_leaves_ready_are_served_without_another_wake` would fail at 615e0824. The slice is 10,773 B, under the 16 KiB slice, so the old poll was false while `reads_cut` was set.
- `input_left_behind_an_esc_cut_is_taken_without_another_wake` would also fail there: the plan took 2 bytes, the cut took 1, and `input < v.input` was 2 < 2, which is false.
- Both are `cfg(windows)` engine tests, so I traced them but could not run them.
- `the_wait_polls_on_what_the_turn_left_not_on_its_plan` is a test of a pure function. It doesn't compile at 615e0824 because `must_poll` doesn't exist there, and on its own it doesn't guard the engine's wiring. The Windows tests above do.

## Parity and hostile-client axes for this delta
- **Parity:** the commit only changes the scheduler. No console API, mode or reply changes, so there is no conhost answer to cite this round.
- **Hostile client:**
  - **Containment and custody:** the error path is unchanged; the `read_in_flight` reset on a wait error was moved, not altered.
  - **Retained memory:** the new `input_len()` adds no buffers.
  - **Amplification:** one slice completing several reads is still capped by the per-call reply budget, and is now served without needing another wake.
  - **Boundaries:** covered by the ESC-cut trace above.

## Blocking findings
None.

## Design questions
None.

## Optional improvements
- `turns_without_another_wake` runs `work()` and `must_poll()` but never `turn()`. A future change to how `turn()` maps `must_poll` to `until` would not be caught. A short comment, or one test that goes through `turn()` with a zero timeout, would cover it.

## Checks performed
| Check | Result |
|---|---|
| `cargo test -p rusty_conhost --offline` (Linux) | 108 passed, 0 failed; `own_pty` has 0 tests on Linux |
| `cargo clippy -p rusty_conhost --all-targets --offline -- -D warnings` (Linux) | passed, no warnings |
| `cargo fmt -p rusty_conhost --check` | clean |
| `python3 .github/scripts/changes.py check` | "539 fragment(s) ok" |
| Windows-target clippy/test | could not run: no Windows target installed (`E0463`) |

## Validation gaps
- **Windows tests:** I couldn't run or even compile the `cfg(windows)` tests, including both new engine tests and `tests/own_pty.rs`. That needs a Windows CI run at `2dfc3a6c`.
- **CI:** I didn't see the PR's CI or `required-gate` results for this head (origin serves only the PR ref), so I can't call CI green.

## Verdict
**No blocking findings.** This covers K1 and the new commit. It depends on Windows CI passing at this head, which I could not observe.
