<!-- conhost/1246-r4 run 3, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 150 s, 701109 tokens, $0.76 -->

K1 is fixed at this head and I found no new defects in the commit that fixes it, so there are **no blocking findings**. The verdict is limited by two things I couldn't check: the Windows-only tests, and CI for this head.

## Pinned review
- **Repository / PR:** Rusty-Mill/rusty_mill #1246
- **Base:** `66f4bc38c8181fd669c58f8e34df385a6afa895e`
- **Head:** `2dfc3a6cd2136d98065b031cf0f65601568dcbd7`. I fetched `pull/1246/head` and it matches this SHA.
- **Scope:** the head commit `2dfc3a6c` ("decide the engine's wait on what the turn left") is the delta since the earlier review of `615e0824`. I re-checked K1 at the head, against the whole diff from the base.

## K1 (P2): the engine waits on a poll decision made before the turn's events — **fixed**
- **Then:** `Turn.poll` was worked out in `sched::turn` before the turn's events. Take the ESC case: two writes, `"\x1b"` then `"x"`, put 2 bytes in the lane, so the plan takes 2. `take_input` cuts the slice after the ESC (`runtime.rs:264-279`), so 1 byte is taken. The old test `input < v.input` gives `2 < 2`, which is false, so the engine blocked with 1 byte still queued. A slice that left `reads_cut` set also blocked. In both cases nothing wakes the auto-reset waker again (source-traced).
- **Now:** `Engine::turn` (`runtime.rs:527-553`) calls `work()` first, then `must_poll()` (`runtime.rs:606-608`). That builds a fresh view: `input_len()`, `output_len()` and `console.reads_ready()` as the turn's events left them. It then calls `sched::must_poll` (`sched.rs:102-104`), which is `reads_ready || (input > 0 && output <= 80 KiB)`.
- **Can it busy-spin?** No. I checked that every state where it polls makes progress:
  - **`reads_ready`:** `serve_reads` clears `reads_cut` first, and only sets it again after at least one read has completed (`built > 0`, `read.rs:450-478`). There are at most 64 waiting reads, so this ends.
  - **`input > 0` with output under 80 KiB:** the plan takes `min(input, 16 KiB) > 0`. `take_input` can't return 0 bytes: ESC ends only ever increase and lie past the current position, and an end is popped once it's reached. So every turn shrinks the lane.
  - **Output over 80 KiB:** no poll. The reader's drain wake fires above 64 KiB (`DRAIN_WAKE_ABOVE`, `runtime.rs:229`), and the echo hold applies only above 80 KiB, so a wake is guaranteed.
  - **Wakes:** control flags and writes still signal the waker. A write that lands between `must_poll` and `wait` leaves the event signalled. After `work()`, `reply` is always taken. A dead console tears the server down, which ends `run`.
- **Docs:** they agree with the code. §7.2 step 6 says to poll "when steps 2–4 left work they could still do", and the new §7.4 "Read reply" row says "the next turns serve the rest before taking new input, without waiting for more".

## Blocking findings
None.

## Design questions
None.

## Optional improvements
1. **The new engine tests check the decision, not how `turn()` uses it.** `turns_without_another_wake` (`runtime.rs:932-942`) calls `work()` and `must_poll()` itself. If someone changed `turn()` back to blocking (`let until = None;` at `runtime.rs:530`), no test would fail. The fix could drive `Engine::turn` itself with a watchdog thread that fails the test if it blocks. It needs Windows, like the other engine tests.
2. **A failed assertion leaks the `ping` child and the engine.** In `reads_a_slice_leaves_ready_are_served_without_another_wake` and `input_left_behind_an_esc_cut_is_taken_without_another_wake`, a failing assertion skips `teardown()` and `kill_single`. A guard that kills on drop would match what `197fae026` did for the interactive tests.

## Checks
| Check | Result |
|---|---|
| `cargo test -p rusty_conhost` (Linux, offline) | **Passed:** 108 unit tests (incl. `sched::tests::the_wait_polls_on_what_the_turn_left_not_on_its_plan` and the fixture replay); `own_pty.rs` ran 0 tests on Linux |
| `cargo clippy -p rusty_conhost --all-targets -- -D warnings` (Linux) | **Passed**, no warnings |
| `python3 .github/scripts/changes.py check` | **Passed**: 539 fragments ok |
| New tests at the old commit `615e0824` / base | They don't compile there (`must_poll` and `work` don't exist yet), so they fail there |

## Validation gaps
- **Windows tests:** the two new engine tests, the rest of `runtime.rs`, and `own_pty.rs` only build on Windows. No Windows target is installed here, so I couldn't build or run them, or check that the `#[cfg(windows)]` re-export of `owing_large_reads` compiles. Running `cargo test -p rusty_conhost` on Windows would settle it.
- **CI:** I couldn't see CI for the head; the sandbox blocked access to `api.github.com`. I haven't seen `required-gate` or the Windows jobs pass.

## Verdict
**No blocking findings.** This depends on the Windows tests and CI passing for `2dfc3a6c`, which I couldn't see myself.

The working tree shows `.claude/settings.json` as modified. That's the sandbox's placeholder file, not a change from this PR, so don't stage or commit it.
