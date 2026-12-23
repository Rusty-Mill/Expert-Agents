<!-- conhost/1378-r1 run 2, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 407 s, 2250811 tokens, $1.88 -->

I found blocking defects, but the review has a hole: the sandbox blocked github.com, so I couldn't clone microsoft/terminal. None of the conhost parity claims below have a `path:line` citation.

## PR 1378 — Rusty-Mill/rusty_mill
- Base: `594a5fe11242eac430538a03a643f862bed5218a`
- Head: `3d537c2caa0d77ef89032fa7e711613bbd93c59c` (the fetched `pull/1378/head` matches it)

**APIs and paths the diff touches:**
- `GET_SCREEN_BUFFER_INFO` is now held after a resize.
- `Event::Resize` marks the cursor as possibly wrong.
- In terminal input, a CPR (`CSI r;c R`) received while the host is waiting becomes a cursor update instead of a key.
- New `Effect::AwaitCursor` and `Event::CursorWaitExpired`, with the 500 ms deadline in `runtime.rs`.
- `sched`: no packet is taken while a CPR is awaited.

**Conhost oracle:** not available. Every ConPTY claim the PR makes is unverified (GH#18725, `WaitForConptyCursorPositionToBeSynchronized`, `CaptureNextCursorPositionReport`). They are listed under validation gaps.

## Blocking findings

**1. P1: output the host emits between the DSR and its CPR is undone, so the resync itself makes the cursor drift (executed)**
- **Where:** `src/console/sync.rs:98-112` (`cursor_reported` → `place_cursor`). Echo during the wait comes from `src/console/read.rs` (`resume_input`). Parked writes keep being pumped while a CPR is awaited (`src/sched.rs:122`, `pump_writes: v.writes_ready`).
- **Trigger:** host output with no packet behind it, sent while the CPR is in flight:
  - cooked-read echo of keys typed during the round trip;
  - a parked write pumped on output drain while another thread or process holds the screen buffer info call. This path is source-traced only.
- **Trace (executed):** a scratch probe in `output.rs` tests with a 10×3 host and a terminal model.
  1. A cooked `ReadConsole` is waiting, then the terminal resizes to 10×4.
  2. A GetConsoleScreenBufferInfo call is held, and DSR 6 goes out. The terminal answers `ESC[1;1R`.
  3. The user types `ab`, and the host echoes it after the DSR. Host cursor (2,0), terminal cursor (2,0).
  4. The CPR arrives and moves the host's cursor to **(0,0)**, while the terminal's stays at **(2,0)**.
  5. The held call reports column 0. Before this PR the two cursors agreed here.
- **Doc conflict:** this breaks the invariant the PR records in design §5.7 and V3 ("absolute positioning lands on the terminal's rows"). §5.7:455 already admits the problem for resizes ("the answer may predate it"), but the code only handles resizes.
- **Fix:** record the output position when the DSR is queued. If the host has emitted anything after it by the time the CPR arrives, treat the CPR as stale: ask again within the original deadline, or answer from the model. Alternatively, hold echo and parked-write pumping while waiting.
- **Regression test:** the probe above as a core test. It asserts the host cursor equals the terminal Grid's cursor after typed echo lands between the DSR and the CPR. Add a parked-write variant with `output_drained` in the same window.

**2. P2: the documented 500 ms bound isn't a bound (executed)**
- **Where:** `src/console/sync.rs:132-135` re-arms on a stale re-ask, and `src/runtime.rs:992` sets `cursor_until = now + CURSOR_WAIT` on every `AwaitCursor`.
- **Doc conflict:** the change fragment says the call is held "until the terminal's CPR moves the host's cursor or 500 ms pass"; design §5.7:456 says "With no answer in 500 ms".
- **Trace:** in a probe, 5 resize-then-CPR cycles gave 5 `AwaitCursor` re-arms, and the call was still held. Each resize that lands between a DSR and its CPR adds up to 500 ms, during which the console takes no packets for any client. That is unbounded while resizes keep coming, for example during a window drag.
- **Fix:** keep the first deadline across re-asks, or document the per-ask bound in the fragment and in §5.7.
- **Regression test:** a fuzz-engine or `sched` test that the deadline isn't moved by a stale re-ask. The existing `a_resize_while_asking_asks_again` asserts the re-arm, so it would have to change.

**3. P2: provenance — `sync.rs` ports conhost logic that `THIRD_PARTY_NOTICES.md` doesn't list**
- **Where:** the `sync.rs:14-20` header says the behaviour follows conhost's `screenInfo.cpp`, `ApiDispatchers.cpp` and `InputStateMachineEngine.cpp` and points to "see THIRD_PARTY_NOTICES.md". The notices list neither `src/console/sync.rs` nor those sources for it.
- **Also unverified:** whether the pinned commit `09beddc6` contains the GH#18725 code at all.
- **Fix:** add a `sync.rs` bullet to the notices, and re-pin the commit if `09beddc6` predates #18725.

## Design questions
- **A late CPR reaches the client as input (executed).** §5.7:457 (new in this PR) says "A CPR outside a wait is input", and it applies to the host's *own* DSR answered after the 500 ms expiry.
  - After `CursorWaitExpired`, `ESC[3;2R` became 6 text records for a VT-input client (edit.exe style).
  - `ESC[1;8R` became 8 records (a wrapped Ctrl+Alt+Shift+F3) for a legacy client.
  - Plausible triggers:
    - the DSR is queued behind output above `INPUT_PAUSE_ABOVE` (`sched.rs:111`);
    - input is paused because pending input or echo holds it.
  - Before this PR the host never sent a DSR, so the leak is new. I believe conhost keeps its capture flag armed until a CPR arrives, but I couldn't check that.
  - Suggest swallowing the next CPR after an expired wait.

## Optional improvements
- The §5.7 text before the new paragraph ("the content and the cursor row differ until the screen is redrawn", and GetConsoleScreenBufferInfo "say B / C / D") is now partly stale. It should point forward to the resync.
- Add an "As built" note for #1375 under reserved §10 row 10.
- The `runtime.rs` deadline handling (`earliest`, clearing `cursor_until`) has no Linux-level test.

## Failure classes
- **Containment:** ruled out. A short descriptor or a non-output handle is answered at once (`bad_calls_fail_without_waiting`), and the resize path is reachable only from the terminal, not from a client.
- **Retained memory:** ruled out. No packet is taken while waiting, so at most one 92-byte held call exists in the engine, and it counts in `waiting()`.
- **Amplification:** ruled out. Each held call costs one 4-byte DSR, and one CPR completes at most one call in the engine.
- **Boundaries:** ruled out. A CPR is one terminal write, and the decoder only flushes at write ends (`take_input` end semantics). rusty_term reports the cursor screen-absolute even under DECOM, which matches `place_cursor`, and `Grid::set_cursor` clamps out-of-range positions.
- **Custody:** ruled out. No new spawn or close paths; held calls are dropped on close.

## Checks
| Check | Result |
|---|---|
| `cargo test -p rusty_conhost` at head | 293 lib + 7 example tests passed; `own_pty` ran 0 tests (Windows only) |
| `cargo clippy -p rusty_conhost --all-targets -D warnings` | clean |
| `python3 .github/scripts/changes.py check` | 613 fragments ok |
| `v3_the_cursor_resyncs_from_the_terminal_after_a_resize` run at base | fails at base, so it guards the change |
| New `sync.rs` and `sched` tests at base | not run; they use symbols the PR adds, so they can't compile at base |
| Probes in a scratch export | findings 1 and 2 and the design question, as above |

## Validation gaps
- **No conhost oracle** (github.com refused by the sandbox). Unsettled questions:
  - Does ConPTY send DSR 6 at the resize, or at the next GetConsoleScreenBufferInfo?
  - Does it swallow a late CPR?
  - Is its wait 500 ms total per call?
  - Which APIs wait?
  - Does conhost have finding 1's race?
- **Windows probe to settle these:** under ConPTY and the own host, one thread runs `conhost_probe mark` after a resize while another writes 1 MiB or a cooked read echoes. Compare the reported row with the terminal's.
- **Not run (no Windows):** `own_pty.rs::a_client_positioning_from_the_cursor_follows_the_terminal_after_a_resize` and the D4 run. I haven't seen CI for this head.

## Verdict
**Changes required.**
