<!-- conhost/1378-r1 run 4, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 405 s, 1924927 tokens, $1.74 -->

# Review: Rusty-Mill/rusty_mill PR #1378 (issue #1375, resync the cursor after a resize)

- **Base:** `594a5fe11242eac430538a03a643f862bed5218a`
- **Head:** `3d537c2caa0d77ef89032fa7e711613bbd93c59c`. `git fetch origin pull/1378/head` returned this SHA, and it matches the checkout.
- **Commits:** 7cf90e2b6, 5e93e0f17 and 3d537c2ca. They touch 13 files (+606/−12).

**Verdict: changes required.** There are four blocking findings: one P1 and three P2. Please also note that I could not verify parity against conhost's source (see validation gaps), so that part of the review still needs doing.

## Step 1: what the diff touches

| Touched | What conhost does under ConPTY | conhost test | Client |
|---|---|---|---|
| GetConsoleScreenBufferInfo, held after a resize | The PR claims `ServerGetConsoleScreenBufferInfo` calls `SCREEN_INFORMATION::WaitForConptyCursorPositionToBeSynchronized`, which waits up to 500 ms (GH#18725). **Not verified:** I couldn't get the source. | Couldn't search | PSReadLine positions absolutely from the cursor this call returns. libuv's resize-watcher thread and .NET's `ConsolePal` (`Console.WindowWidth`) also call it. These are from memory, not from source. |
| Resize signal sets the cursor as possibly wrong | PR claims GH#18725. Not verified. Also unknown: whether ConPTY sends DSR 6 when the resize happens or at the next GetConsoleScreenBufferInfo. | Couldn't search | Same as above |
| CPR captured from terminal input | PR claims `InputStateMachineEngine::CaptureNextCursorPositionReport`. Not verified. Also unknown: whether the capture survives the 500 ms timeout. | Couldn't search | cmd, PSReadLine, edit.exe (all read F3 keys) |

## Blocking findings

### 1. P1: a parked write emitted while the CPR is pending leaves the host cursor wrong

**Where:** `src/console/sync.rs:106-109` (`cursor_reported` → `place_cursor`), together with `src/sched.rs:122` / `src/runtime.rs:737` (parked writes still get pumped) and `src/console.rs:845` (`OutputDrained` → `pump`).

**Trigger:** a write is parked behind a full output queue (more than `CLIENT_BUDGET`, 64 KiB) when a resize is followed by a GetConsoleScreenBufferInfo from another thread or process.

**Scenario (executed):**
1. The resize sets the cursor Dirty. The GetConsoleScreenBufferInfo call is held, and DSR 6 is queued behind the backlog.
2. While the wait runs, `read_admitted` blocks new packets, but `OutputDrained`/`pump_writes` keeps emitting parked writes. Each one moves the Grid cursor and puts bytes *after* the DSR.
3. The terminal's CPR reports where its cursor was at the DSR, which is before that output. `place_cursor` moves the host's cursor back there and sets the state to `Clean`.
4. The host stays wrong until the next resize. This is the same absolute-positioning drift the PR is meant to fix.

**Probe:** I added a scratch test to `output.rs` with an 8-column screen, two 64 KiB fills, a parked `\r\nA\r\nB\r\nC`, a resize from 5 to 6 rows, then GetConsoleScreenBufferInfo → drain → the terminal model's CPR.
- With the write parked, the host cursor ends at **(7,5)** and the terminal's at **(1,5)**.
- The control (the same write issued after the resync) matches.

**Why it's a divergence:** ConPTY has no parked writes. Its API thread is blocked during the wait, so no client output lands between the DSR and the CPR. This isn't recorded in §5.10, and §5.7's new text says only that "terminal input keeps flowing".

**Real client:** any program where one thread writes heavy output while another reads the window size after a resize. Examples are libuv's resize watcher in node and .NET's `Console.WindowWidth` (both from memory). Multi-process consoles, such as concurrent build jobs, hit it too.

**Fix:** keep parked writes from emitting while a CPR is pending, or track the host cursor's movement since the DSR and add it to the CPR position. Then document the rule in §5.7.

**Regression test:** a core test like my probe, in which `host == terminal` must hold with a parked write.

### 2. P2: §5.10's V11 rationale is now false

**Where:** `docs/projects/term/conhost/design.md:494`.

V11 justifies answering client DSRs locally partly because "a CPR never has to be told apart from a modified F3 key on input". This PR makes the host do exactly that: `read.rs:139-145` consumes `CSI 1;5R` (Ctrl+F3) as the CPR during a wait. The change updates V3 but leaves V11 as it was.

**Fix:** reword V11 to cover the wait window, and point to §5.6's line about ambiguous sequences.

### 3. P2: `sync.rs` claims a ported-code notice that doesn't exist

**Where:** `src/console/sync.rs:14-20` and `THIRD_PARTY_NOTICES.md`.

`sync.rs` carries the Microsoft MIT notice and says "see THIRD_PARTY_NOTICES.md". But the notices file lists only `msg.rs`, `console.rs`, `input.rs`, `cooked.rs`, `ctrl.rs`, `read.rs` and `screen.rs`/`output.rs`, and this PR doesn't change it.

**Fix:** add a `src/console/sync.rs` entry naming `screenInfo.cpp`, `ApiDispatchers.cpp` and `InputStateMachineEngine.cpp`.

### 4. P2: nothing tests the runtime's 500 ms deadline

**Where:** `src/runtime.rs:410-413`, `:721-724` and `:992`, plus `earliest()` at `:1170`.

Every test that ends a wait without a CPR injects `Event::CursorWaitExpired` itself: the core tests, and the fuzz engine with its own `cursor_armed`. If the runtime's arming or `earliest` broke, a terminal that never answers DSR 6 would block every packet for every client indefinitely, and no test would go red. The only runtime test, the Windows `own_pty` one, covers the case where the terminal answers.

**Fix:** add both of these:
- an `own_pty.rs` test whose `Terminal` drops DSR replies, asserting the held call completes in about 500 ms to 1 s;
- a unit test of `earliest`.

## Design questions

- **Repeated resizes can extend the wait.** A resize during the wait makes the next CPR stale. The host then asks again, and `Effect::AwaitCursor` re-arms `cursor_until = now + 500 ms` (`runtime.rs:992`). So while a window drag keeps interleaving resizes with CPRs, packets for all clients are held longer than 500 ms. The change fragment says calls are held "until … CPR … or 500 ms pass". Either cap the total wait from the first ask, or document the extension. This depends on what conhost does, which I couldn't check.

## Optional improvements

- §10 has no row or "As built" note for #1375. Row 10 is "reserved for issues found at the milestone"; consider recording it there.
- `held_info` isn't counted in `parked`. I've ruled this out as a cap problem: at most one call is held, because no READ_IO is issued while waiting, and its descriptor is capped at `WRITE_BACK_CAP`. A comment saying so would help.

## Step 2: failure classes

- **Containment:** short descriptors and non-output handles are answered immediately (test `bad_calls_fail_without_waiting`). Held calls re-check their handle when answered. Closing the console drops them (`close` → `drop_held_info`). Ruled out.
- **Retained memory:** at most one held call (reasoning above), up to `WRITE_BACK_CAP` + 8 bytes, for at most 500 ms. Ruled out, except for the extension described under design questions.
- **Amplification:** one CPR completes at most one or two held calls, and DSR 6 is 4 bytes per ask. Ruled out.
- **Boundaries:** the CPR goes through the byte-at-a-time decoder, so a split anywhere in the sequence still reassembles. A CPR that is stuck behind `echo_held`/`reads_cut` until the timeout falls under the late-CPR gap below.
- **Custody:** the PR adds no new failure path that drops the child or the server handle. `AwaitCursor` can't come after `CloseServer` (the fuzz engine asserts this).

## Step 4: which tests guard what

| Behaviour | Test | Red at base? |
|---|---|---|
| Resync at core level | `v3_the_cursor_resyncs_…`, `after_a_resize_the_info_waits_…` | Yes: at base the call is answered immediately, so status ≠ `i32::MIN` |
| Scheduler holds packets | `an_awaited_cursor_holds_packets_but_not_input` | Yes: the field doesn't exist at base |
| Pending wrap kept | `a_cpr_at_the_cursor_keeps_its_pending_wrap` | Guards the equality check in `place_cursor` |
| CPR outside a wait | `a_cpr_nobody_asked_for_is_still_input` | Passes at base by design: a guard against regressions, not a red test |
| Runtime deadline | none | Finding 4 |
| Parked-write interleave | none | Finding 1 |

## Checks run

- `cargo test -p rusty_conhost`: **293 + 7 passed**, run on a clean scratch clone at the head, building into `$TMPDIR`.
- `cargo test -p rusty_conhost --features fuzz`: **passed** (293 + 7).
- `cargo clippy -p rusty_conhost --all-targets -- -D warnings`, with and without `--features fuzz`: **clean**.
- `python3 .github/scripts/changes.py check`: **613 fragments ok**.
- Probes, executed in the scratch copy only:
  - parked-write interleave: **fails as described in finding 1**; the control passes;
  - late CPR: see the gaps below.

## Validation gaps

- **No conhost source.** github.com was denied by the sandbox's network proxy, so I couldn't clone microsoft/terminal at `09beddc6`. None of the conhost behaviour in the step 1 table is cited. Settling it needs that clone, or for you to allow `github.com` for this session. Specifically, it should check:
  - where `WaitForConptyCursorPositionToBeSynchronized` is called;
  - when the DSR is sent;
  - whether a stale ask is repeated;
  - whether the capture flag survives the timeout;
  - the matching cases in `VtIoTests` and `ScreenBufferTests`.
- **Late CPR (executed).** After `CursorWaitExpired`, a CPR at row 1 (`ESC[1;1R`) reaches the input queue as an **F3 key-down/up pair (vk 114)**; one at another row is dropped. It's a defect if ConPTY keeps capturing after the timeout. A Windows probe with a terminal that answers DSR 6 after 600 ms would settle it.
- **Echo during the wait.** Typed input keeps flowing, so a pending cooked read's echo lands between the DSR and the CPR. This is the same mechanism as finding 1, but conhost's input thread may do the same during its wait, so I haven't counted it as a finding.
- **Windows code wasn't compiled or run.** `runtime.rs`, the `own_pty.rs` test `a_client_positioning_from_the_cursor_follows_the_terminal_after_a_resize` and the probe's new `mark` command only build on Windows, and the Windows target isn't installed here. I haven't seen CI results for this head.
