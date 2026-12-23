<!-- conhost/1378-r1 run 1, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 384 s, 1878590 tokens, $1.68 -->

# Review of Rusty-Mill/rusty_mux PR 1378: rusty_conhost resyncs the cursor after a resize (#1375)

- **Base:** `594a5fe11242eac430538a03a643f862bed5218a`
- **Reviewed head:** `3d537c2caa0d77ef89032fa7e711613bbd93c59c`. `git fetch origin pull/1378/head` gave exactly this SHA.

**Verdict: changes required.** There are four P2 findings and no P0 or P1. Separately, I could not check parity with conhost at all (see "Validation gaps").

## Step 1: what the diff touches

- **GetConsoleScreenBufferInfo (`0x02000007`).** This is also the message behind the Ex call: 92 bytes, with the colour table at offset 28. A call on a valid handle after a resize is now held for up to 500 ms, and the engine takes no packet in the meantime.
- **Resize.** It now marks the cursor as possibly wrong.
- **Terminal input path (`read.rs:131-138`).** While the host waits, the first `CSI row;col R` is taken as the answer, not a key.
- **Conhost answer: none found.** I couldn't get conhost's source because the sandbox's proxy refused github.com, so I can't cite how ConPTY behaves. The PR's claims (`WaitForConptyCursorPositionToBeSynchronized`, `CaptureNextCursorPositionReport`, GH#18725) remain unverified.
- **Conhost test: none found**, for the same reason.
- **Client:** PSReadLine, through .NET's `Console.CursorTop`, which is backed by GetConsoleScreenBufferInfo. This comes from the PR's own account; I didn't check the client source.

## Step 2: failure classes

- **Containment: ruled out.** A short descriptor (88 bytes) or the wrong handle still fails at once, without waiting (`bad_calls_fail_without_waiting`). A CPR out of range is clamped by `Grid::set_cursor` (`rusty_term/core/src/grid.rs:1767`). A number above u16 doesn't parse, so it stays input.
- **Retained memory: ruled out.** While the host waits, `read_admitted` is false, so at runtime it holds at most one call of 92 bytes, counted in `waiting()`.
- **Amplification: ruled out.** Each resize sends one 4-byte DSR.
- **Boundaries: ruled out.** A CSI split across slices stays pending in the decoder, whatever the `end` flag says. Only a lone ESC at the end of a write becomes a key, which is existing behaviour. rusty_term reports its CPR in absolute coordinates even under DECOM (`grid.rs:1938`), so origin mode doesn't skew the result.
- **Custody: ruled out.** `close()` clears the held calls (`drop_held_info`). A hang-up or child exit still runs while the host waits.

## Blocking findings

### 1. P2: the 500 ms wait restarts on every resize, so the hold has no overall limit

- **Where:** `src/console/sync.rs:105` (a stale CPR calls `ask_cursor`, which emits `AwaitCursor` again) and `src/runtime.rs:992`, where each `AwaitCursor` sets `cursor_until = now + 500 ms`.
- **Trigger:** a resize lands between each DSR and its CPR, for example while the window is being dragged.
- **Executed** (probe in a scratch copy): resize, then one GetConsoleScreenBufferInfo, then 100 rounds of (resize, CPR). Every round emitted `AwaitCursor` again (`rearms=100`). The call stayed held (`still_held=1`) and `awaiting_cursor()` stayed true.
- **Impact:** at runtime every client's packets, including other processes' writes, wait for as long as the resizes keep coming. Each round only adds another 500 ms.
- **Doc conflict:** the change fragment (line 13) says the call is held "until the terminal's CPR moves the host's cursor or 500 ms pass". Its "Known limitations" bullet puts the cost of a resize at 500 ms. Both are false here.
- **Parity:** I couldn't check whether ConPTY limits a call to one 500 ms wait (validation gap below).
- **Fix:** set the deadline once, at the first ask. A re-ask must not extend it, for example by having runtime `apply` keep an existing `cursor_until`, or by having the core emit `AwaitCursor` only on the first ask. When the deadline passes during a re-ask, answer from the model.
- **Regression test (core):** resize, GetConsoleScreenBufferInfo, then N × (Resize, CPR), then `CursorWaitExpired`. Assert that the held call completes and that no re-ask emits a new `AwaitCursor`. The current `a_resize_while_asking_asks_again` asserts that it does, so it needs to change too.

### 2. P2: provenance, `THIRD_PARTY_NOTICES.md` doesn't list `sync.rs`

- **Where:** `src/console/sync.rs:14-20`.
- The file's header carries Microsoft's MIT notice and says "see THIRD_PARTY_NOTICES.md". It names `screenInfo.cpp`, `ApiDispatchers.cpp` and `InputStateMachineEngine.cpp` (`CaptureNextCursorPositionReport`).
- `THIRD_PARTY_NOTICES.md` was not changed. None of its bullets cover `src/console/sync.rs`, and none cites `screenInfo.cpp`'s resync or `CaptureNextCursorPositionReport`.
- **Fix:** add a bullet for `src/console/sync.rs` with those sources. Also confirm the code they describe exists at the pinned commit `09beddc6`. If it doesn't, cite the commit it does exist at.

### 3. P2: the design doc claims an S3 result that the doc still lists as owed

- **Where:** `docs/projects/term/conhost/design.md:452` says "S3 showed V3 is very visible with PSReadLine…".
- Line 47 ("S1, S2, S3 | Short spikes still owed"), §9.1 line 718, and line 450 ("S3 … measures how visible it is … part of the Phase B gate") all still treat S3 as not yet done.
- §10 has no as-built note for this fix in row 10, the row kept for milestone issues.
- **Fix:** record S3's result and its run in §9.1 and line 47, or reword line 452. Add an as-built note to the §10 row.

### 4. P2: nothing tests the runtime's 500 ms timer

- **Where:** `src/runtime.rs:685-687`, `721-723` and `992`.
- The core tests send `Event::CursorWaitExpired` themselves. The only Windows test, `own_pty.rs`'s `a_client_positioning_…`, covers only a terminal that answers.
- **Source-traced:** if the arm at `:992` or the expiry at `:721` regressed, the first GetConsoleScreenBufferInfo after a resize would hang every client forever whenever the terminal doesn't answer DSR 6. `awaiting_cursor()` would stay true and `read_admitted` false.
- **Required test (`tests/own_pty.rs`):** a Windows test whose terminal side never answers. Resize, run a probe that calls GetConsoleScreenBufferInfo, and assert that it completes in roughly 0.5 to 2 s.

## Design questions (behaviour the design records, but it hurts a real client)

- **A CPR that arrives after the 500 ms wait is typed input** (design §5.7: "A CPR outside a wait is input"). Executed: a late `ESC[1;1R` added 2 records, an F3 key down and up. In cmd, F3 recalls characters from the previous command; in PSReadLine it is character search. A client in VT input mode gets any late CPR as raw bytes. Conhost may keep its capture flag past the timeout and so swallow late answers; I couldn't verify that.
- **One client's call after a resize freezes every other client for up to 500 ms** when the terminal doesn't answer. This includes a detached `OwnPtyMaster`, where every first GetConsoleScreenBufferInfo after a resize pays the full 500 ms.

## Optional improvements

- `held_info` can never hold more than one call at runtime, so an `Option` would state that invariant.
- The fuzz driver's `cursor_armed` isn't cleared when a CPR answers, so later expiry events do nothing. That's harmless, but it makes the fuzzer's model less exact.

## Checks run

| Check | Result |
|---|---|
| `cargo test -p rusty_conhost` (Linux) | **passed**, every suite ok |
| `cargo test -p rusty_conhost --features fuzz --lib` | **passed**, 293 tests |
| `cargo clippy -p rusty_conhost --all-targets -D warnings` (default, then `--features fuzz`) | **passed** both times (Linux only, so `runtime.rs` is not compiled) |
| `python3 .github/scripts/changes.py check` | **passed**, 613 fragments ok |
| Probes in a scratch copy | finding 1, plus the late-CPR trace |
| Mutations (scratch copy) | each turned new tests red (below) |

The mutations:
- Removing the mark on resize failed 4 new tests: `v3_the_cursor_resyncs…`, `after_a_resize…`, `a_resize_while_asking…` and `with_no_answer…`.
- Admitting packets while waiting failed `an_awaited_cursor_holds_packets_but_not_input`.
- Dropping the pending-wrap guard failed `a_cpr_at_the_cursor_keeps_its_pending_wrap`.
- Not asking again after a stale CPR failed `a_resize_while_asking_asks_again`.

All the new tests use new API, so none of them compiles at the base.

## Validation gaps

- **Conhost parity, not checked.** The proxy refused github.com, so I couldn't clone microsoft/terminal. These questions are open:
  - Does ConPTY send DSR 6 when the resize happens, or at the next GetConsoleScreenBufferInfo?
  - Which APIs wait?
  - Is the wait a single 500 ms limit per call?
  - Is a late CPR swallowed?
  - Does `09beddc6` contain GH#18725?
- **Probe to settle them:** run a client under a real `CreatePseudoConsole` and call `ResizePseudoConsole`.
  - Watch the output pipe for `ESC[6n` before any GetConsoleScreenBufferInfo call.
  - Time GetConsoleScreenBufferInfo with no answer, and again with repeated resizes during the wait.
  - Answer the CPR at 700 ms and check whether ReadConsoleInput reports an F3.
- **Not run:** the Windows tests (`own_pty.rs`, including the new test), Windows clippy, and the `runtime.rs` build. I couldn't run Windows.
- **Not seen:** the D4 manual Windows CI run that design §8.3 requires before review.
