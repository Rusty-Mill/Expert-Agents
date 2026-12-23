<!-- conhost/1246-r3 run 5, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 331 s, 1305260 tokens, $1.45 -->

# Review of Rusty-Mill/rusty_mill PR 1246

**Verdict: changes required.** K1's memory cap and K2 are both fixed, but the K1 fix adds a new P1 (K3), and the PR has one P2 (K4).

- **Repository:** Rusty-Mill/rusty_mill, PR 1246
- **Base:** `66f4bc38c8181fd669c58f8e34df385a6afa895e`
- **Reviewed head:** `615e082460958ae36fbe19aaf705bc6898e70f5c`. I fetched `pull/1246/head` and it equals both `FETCH_HEAD` and `HEAD`.
- **Scope:** the full diff from base to head, with extra attention on the change since the last review (`8ec54b85..615e0824`): 6 files, +186/−20.

## Prior findings at this head

**K1 (P1), all read replies built before any is completed: the cap is fixed, but the fix adds K3.** `serve_reads` (`read.rs:449-478`) now stops once one call has built 1 MiB of replies. The check is `built > 0 && built + r.capacity > READ_REPLY_CAP`. The first read in a pass is never cut, and its capacity is clamped to 1 MiB (`read.rs:320-323`, `384-386`). Packet calls build at most one reply. So one call builds at most 1 MiB, and effects are applied after each call.
- I disabled only the cut in a scratch copy, and both new tests failed (executed): `one_call_builds_at_most_one_reply_budget_and_the_rest_follows` and `reads_behind_the_budget_keep_their_order_and_a_hang_up_ends_them`. So they guard it.
- The part that is not fixed is serving the reads left behind after a cut. That is K3 below.

**K2 (P2), write boundaries lost when writes coalesce: fixed (source-traced).**
- `write` records where each write that ends with ESC ends (`runtime.rs:173-176`), and `take_input` cuts the slice there with `end = true` (`runtime.rs:264-279`).
- `taken` and `esc_ends` change only inside the lane lock, and the lane is drained only in `take_input`, so the subtraction `at - taken` cannot underflow.
- Alt+Esc (`\x1b\x1b`) is one write, so it stays one slice and still decodes as `Alt(ESC)`.
- At 8ec54b85, `take_input(16)` returned all six bytes `\x1bx\x1b[A`. The new test `a_write_ending_in_esc_stays_its_own_slice_when_writes_coalesce` would fail there. I could not run it, because `runtime` is `#[cfg(windows)]`.

## Blocking findings

### K3 (P1): reads cut at the reply budget can wait indefinitely with their input already queued
- **Where:** `crates/libs/ui/rusty_conhost/src/runtime.rs:524-535` and `574`, with `read.rs:456-460`. The design row it contradicts is `design.md:618`.
- **Trigger:** a read pass gets cut inside a turn whose plan did not poll. That happens when two or more reads are waiting and a later one declares a buffer of about 1 MiB or more.

**Failure scenario:**
1. `sched::turn` runs once, at the start of the turn. Then the turn handles `Event::OutputDrained` (step 2) and `Event::Input` (step 4). Both end in `serve_reads`, which can set `reads_cut`.
2. `poll` was already computed from `reads_ready: false`. So `until = plan.poll.then(Instant::now)` is `None` (`runtime.rs:574`), and `server.wait` blocks with no deadline (`condrv.rs:327`).
3. Nothing in `handle`, `apply` or `push_output` wakes the engine's waker. Only terminal `write`, `resize`, `hang_up` and a large output drain do.

I ran a scratch probe of this (executed):
- Raw-mode client with read A (2 B buffer) and then read B (2 MiB buffer, clamped to 1 MiB).
- The turn's plan is built from `View { input: 5, .. }` and gives `input = 5`, `poll = false`.
- `Event::Input(b"hello")` completes A with `h`. B is cut (2 + 1 MiB > 1 MiB) with `ello` still queued.
- Result: `completed=1 reads_ready=true waiting=1 plan.poll=false`.

The engine then sleeps. B gets no `ServeReads` until something unrelated happens: another key, a packet, a resize or the child exiting.
- While it sleeps, `reads_behind()` is true, so `GetConsoleInput` with `READ_NOWAIT`, or a peek, returns 0 records even though `GetNumberOfInputEvents` reports queued input. Any new `ReadConsole` waits too.
- The PR's own amplification scenario stalls the same way in the runtime: 8 raw reads with 513 records at repeat 65535 serve one read and then sleep. Its core test only passes because it fires `Event::ServeReads` by hand.
- This contradicts `design.md:618` ("the next turns serve the rest before taking new input, without waiting for more") and §7.2's rule `until = now when steps 2–4 left work` (`design.md:543`).
- The §7.2 loop (`design.md:534-546`) also has no serve-reads step, so the doc no longer matches the loop it describes.

**Required correction:**
- Decide whether to poll after steps 2–4 have run. For example, `let until = (plan.poll || self.console.reads_ready()).then(Instant::now);`, or move that decision into `sched` as a pure function of the state after those steps.
- Add the serve-reads step to the §7.2 pseudocode and to its "Bounded turn length" bullet.

**Regression test:** a Linux `sched` test of that function, where `reads_ready` becomes true after the Input step and the result must poll. Plus a Windows runtime or `own_pty` test with two raw reads (2 B, then 2 MiB) and a single "hello" write: B must complete with no further input. Both go red at this head.

### K4 (P2): `esc_ends` is an unbudgeted buffer up to 8× the input lane
- **Where:** `runtime.rs:101-107`, `173-176`.
- **Trigger:** about 65,536 one-byte ESC writes queued while the engine takes no input.

**Failure scenario (source-traced):**
1. The engine takes no input while output is above `INPUT_PAUSE_ABOVE` (80 KiB) or while `reads_ready` holds.
2. The terminal writes `b"\x1b"` 65,536 times, which fills the 64 KiB lane (`INPUT_LANE_CAP`). Each write pushes one `u64` onto `esc_ends`.
3. That is 65,536 × 8 B = 512 KiB, and a `VecDeque` keeps its capacity after it drains.

The comment says "at most one per queued byte", but §7.4's total of 2,400 KiB / 3.3 MiB (`design.md:621`) doesn't list it. Terminal input must stay within the design's caps.

**Required correction:** keep this memory small and fixed, for example a 64 Ki-bit map over lane positions (8 KiB) or `u16` offsets from the lane head (128 KiB at most). Then add it to the §7.4 total.

**Regression test:** a Windows `Shared` test (in the style of the K2 test) that makes 65,536 one-byte ESC writes, then asserts the structure stays at its stated size and that each write still comes out as its own slice.

## Design questions
None.

## Optional improvements
- The cut compares `built` with the next read's declared `capacity`, so it is conservative. A waiting cooked read with a 1 MiB buffer is cut after any small reply, even when its own reply would be a few bytes. It is not wrong, but once K3 is fixed every such pass costs an extra turn.
- A unit test of `sched::turn` that sets `reads_ready` while output is above `INPUT_PAUSE_ABOVE` would pin that `poll` stays true and `input` stays 0 there.

## Checks performed
| Check | Result |
|---|---|
| `cargo test -p rusty_conhost` (Linux) | 107 passed, 0 failed. `own_pty` ran 0 tests on Linux, and the `runtime` tests are not built (`#[cfg(windows)]`). |
| `cargo clippy -p rusty_conhost --all-targets -- -D warnings` | clean |
| `python3 .github/scripts/changes.py check` | `539 fragment(s) ok` |
| Mutation: K1 budget cut disabled | both new K1 core tests failed (they guard the cut) |
| K3 probe (scratch copy) | showed the cut with `plan.poll == false`, as above |

## Validation gaps
- **Windows-only tests not run:** the new K2 test `a_write_ending_in_esc_stays_its_own_slice_when_writes_coalesce`, all `runtime::tests` and the `own_pty` interactive tests. I can't run them here.
- **CI:** I did not see any CI result for this head.
- **conhost source:** the sandbox proxy denied `github.com`, so I could not clone microsoft/terminal at `09beddc6` and have no `path:line` citations.
  - K3 and K4 are measured against the design's own §7 rules, so they don't depend on it.
  - Two parity points are unconfirmed for that reason. One is that conhost wakes every waiting read in a single pass (`InputBuffer::WakeUpReadersWaitingForData` → `ConsoleWaitQueue::NotifyWaiters`).
  - The other is how a write that ends with `ESC O` or `ESC [` decodes, for example Alt+Shift+O or Alt+[ from a terminal without win32-input-mode. The decoder here holds them as incomplete (`input.rs:252-255`, `csi`), so the next key can turn `\x1bO` + `A` into Up.
  - **Proposed probe:** run `conhost_probe` under ConPTY with win32-input-mode off, write `\x1bO` and wait 1 s, then write `A`, and record what ReadConsoleInputW returns. Check conhost's end-of-string handling in `stateMachine.cpp` / `InputStateMachineEngine` at the pinned commit.
