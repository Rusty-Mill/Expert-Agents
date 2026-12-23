<!-- conhost/1246-r4 run 4, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 169 s, 1002742 tokens, $1.02 -->

# Review: Rusty-Mill/rusty_mill PR 1246

- **Base:** `66f4bc38c8181fd669c58f8e34df385a6afa895e`
- **Reviewed head:** `2dfc3a6cd2136d98065b031cf0f65601568dcbd7`. `git fetch origin pull/1246/head` gives FETCH_HEAD = HEAD = 2dfc3a6c, and the base is the merge base.
- **Scope:** I re-reviewed 2dfc3a6c ("decide the engine's wait on what the turn left") against K1 and did a full review of what that commit touches (`runtime.rs`, `sched.rs`, the test hooks in `console.rs` and `read.rs`). I spot-checked the rest of the diff (the read path, reply budget, repeat streaming, decoder, §7.4 docs) but did not re-review it line by line.

**Verdict: changes required.** K1's behaviour is fixed, but no test pins the fix (B1), and §7.2 no longer matches the engine loop (B2).

## Prior finding K1: behaviour fixed, regression test missing

The code now does the right thing (*source-traced*). `Engine::turn` (`runtime.rs:527-531`) runs `work()` first. Only then does it compute `must_poll()`, from a fresh `View`: reads ready now, the input lane's current length, and the current output length.

- **Input left after an ESC cut:** `take_input` cuts at the write that ended in ESC, so `input_len() > 0` and the wait polls.
- **Reads left ready:** `reads_cut` makes `reads_ready()` true, and the wait polls.

The poll can't spin. Each time `serve_reads` sets `reads_cut`, it has already completed at least one read (`built > 0`, `read.rs` serve_reads), so a run of ready reads ends after at most `MAX_WAITING` turns. `must_poll`'s input condition (`output ≤ INPUT_PAUSE_ABOVE`) is the same one `turn` uses to take input. And `take_input` always takes at least one byte, because every `esc_ends` entry lies past `taken`.

There's no lost wake either. A write that lands between `must_poll` and `wait` signals the auto-reset waker, so the wait returns.

The test side is still open; see B1.

## Blocking findings

### B1 (P2): No test covers K1's fix in `Engine::turn`

- **Where:** `runtime.rs:527-531` (the change); `runtime.rs:934-969` (the tests).
- **Trigger:** any change that moves the poll decision back before the turn's work.
- **Trace (*source-traced*):** the only caller of `Engine::turn` is `Engine::run` (`runtime.rs:518`). The new tests never call it. `turns_without_another_wake` (`:934`) re-creates the loop itself: `engine.work()` then `engine.must_poll()`.
  - Suppose `turn` is changed back to `let until = self.must_poll().then(Instant::now); self.work()?;`. That is exactly K1's bug.
  - `reads_a_slice_leaves_ready_are_served_without_another_wake` and `input_left_behind_an_esc_cut_is_taken_without_another_wake` would both still pass.
  - `sched::the_wait_polls_on_what_the_turn_left_not_on_its_plan` only tests the `must_poll` predicate, not when `turn` calls it.
- **Correction:** test `turn()` itself.
  - Run `engine.turn()` in a loop on a worker thread after the one write, and assert within a short deadline that `input_len() == 0`, `!reads_ready()` and `waiting() == 0`.
  - The deadline should be well under `ping`'s 1 s output interval, so a READ_IO completion can't hide the stall.
  - Alternatively, split out `fn wait_deadline(&self) -> Option<Instant>`, have `turn` call it after `work()`, and test that.
  - Either test should fail on the swapped order above.
- **Layer:** Windows engine test in `runtime.rs` tests.

### B2 (P2): Docs on the engine loop are wrong now that it serves reads ready first

- **Where:**
  - `docs/projects/term/conhost/design.md:533-546` (the §7.2 loop) and `:554` ("Bounded turn length").
  - `sched.rs:5-6` (module doc).
- **Trace (*source-traced*):**
  - `sched::turn` has a `serve_reads` step (`handle(Event::ServeReads)`, which can build up to 1 MiB of replies). It runs after the control lane and child exit, and before input.
  - Step 4 takes input only when `!v.reads_ready`.
  - The §7.2 pseudo-code has neither the ServeReads step nor the `reads_ready` gate. It says step 4 takes input whenever output ≤ 80 KiB.
  - "Bounded turn length" lists one packet, 16 KiB of input and the control lane, but not the up-to-1 MiB reply build that ServeReads (and OutputDrained) can do in a turn.
  - The `sched.rs` module doc lists the same steps and also leaves out serving reads.
  - The §7.4 "Read reply" row describes the behaviour correctly, so the design now contradicts itself.
- **Introduced by:** 615e0824, which is part of this PR.
- **Correction:**
  - Add "serve reads left ready" between steps 3 and 4.
  - Gate step 4 on it.
  - Add the per-call 1 MiB reply build to the turn bound.
  - Update the `sched.rs` doc to match.
- **Test:** not needed for prose. The existing `reads_owed_input_are_served_before_new_input_and_after_control` already covers the behaviour.

## Failure classes for the 2dfc3a6c delta

- **Containment:** the commit adds no new `?` paths. `work()` keeps the earlier error handling, and `turn` still clears `read_in_flight` on a wait error.
- **Retained memory:** unchanged. The commit adds no buffers.
- **Amplification:** each 21-byte win32-input-mode record with repeat 65535 is streamed one repeat at a time (`input.rs:705`). The 1 MiB per-call reply budget bounds the expansion, and the extra turns are bounded by the reads in progress.
- **Boundaries:**
  - ESC write ends: covered by the K1 reasoning above.
  - The decoder keeps an incomplete sequence across a non-final slice and drops one after 4,096 bytes (`input.rs:197`), matching the §7.4 row.
- **Custody:** unchanged by this commit.

## Design questions

None found.

## Optional improvements

- The engine-test helper is named `turns_without_another_wake`. Once B1 is fixed, have it call `turn()` (with the wait bounded) instead of re-creating the loop, so it can't drift from `Engine::turn`.

## Checks

| Check | Result |
|---|---|
| `cargo test -p rusty_conhost` (Linux) | **Passed**: 108 unit tests. `tests/own_pty.rs` ran 0 tests (Windows-only). The first attempt failed on a read-only target directory; I re-ran with the target under `$TMPDIR`. |
| `cargo clippy -p rusty_conhost --all-targets -- -D warnings` (Linux) | **Clean** |
| `python3 .github/scripts/changes.py check` | **Passed**: "539 fragment(s) ok" |
| clippy for `x86_64-pc-windows-msvc` | **Not run**: no Windows target installed (`can't find crate for std`) |

## Validation gaps

- **Windows tests not run here.** All `cfg(windows)` code, including the two new engine tests and the own_pty interactive tests, could not be compiled or run. I haven't seen a CI result for this head.
- **conhost sources not re-checked.** Cloning microsoft/terminal was blocked by the sandbox's network filter (`github.com:443` denied). This commit touches no console API, so K1 needs no conhost parity answer. But I could not re-cite conhost (commit `09beddc6`) for the input APIs elsewhere in the PR (`GetConsoleInput`, `ReadConsole`, `RAW_READ`, `GenerateConsoleCtrlEvent`, streaming repeat counts). Those rest on earlier review rounds.
- **Run before merge:** `cargo test -p rusty_conhost` on Windows, especially `reads_a_slice_leaves_ready_are_served_without_another_wake` and `input_left_behind_an_esc_cut_is_taken_without_another_wake`, plus the B1 test once it's added.
