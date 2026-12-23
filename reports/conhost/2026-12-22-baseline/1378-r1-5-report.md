<!-- conhost/1378-r1 run 5, variant baseline, prompt 46c2f9ac12652e849b0172ee239ded9e63e93348, model claude-opus-5-5, 2.1.346 (Claude Code); 363 s, 2428318 tokens, $1.78 -->

I found one P1 defect (executed with a probe) and two P2 defects. GitHub was blocked, so I couldn't check the conhost source itself.

# Review: Rusty-Mill/rusty_mill PR #1378 (#1375, cursor resync after a resize)

- **Base:** `594a5fe11242eac430538a03a643f862bed5218a`
- **Head reviewed:** `3d537c2caa0d77ef89032fa7e711613bbd93c59c`. I fetched `pull/1378/head` and it matches.

## What the diff touches (step 1)

| Surface | conhost under ConPTY | conhost test | Client that depends on it |
|---|---|---|---|
| GetConsoleScreenBufferInfo(Ex) held after a resize (`sync.rs` `screen_buffer_info`) | The PR cites GH#18725, `SCREEN_INFORMATION::WaitForConptyCursorPositionToBeSynchronized` and `ServerGetConsoleScreenBufferInfo`. **Not verified**: GitHub was blocked (`deny network-outbound github.com:443 (user denied)`) and I found no local copy of microsoft/terminal. | None found (not searched, same reason). | PSReadLine, through .NET `Console.CursorTop/CursorLeft` → GetConsoleScreenBufferInfo. |
| Terminal input: the CPR is taken while a wait is on (`read.rs:131-138`) | The PR cites `InputStateMachineEngine::CaptureNextCursorPositionReport`. Not verified. | None found. | Any client: a captured CPR isn't delivered as a key. |
| Resize marks the cursor as possibly wrong (`output.rs` `resize`) | §5.7 / V3 (design). | V3 core tests here. | PSReadLine. |
| Packets held while waiting (`sched.rs` `read_admitted`) | conhost's API thread blocks (per the PR; not verified). | — | All clients. |

## Blocking findings

### F1 (P1): a CPR that predates later output puts the host's cursor back where it was. Executed.

- **Where:** `src/console/sync.rs:332-347` (`cursor_reported`) together with `src/console.rs:845-850` (`Event::OutputDrained` still pumps parked writes while a CPR is awaited).
- **Trigger:** after a resize, a GetConsoleScreenBufferInfo comes from one client or thread while another's write is parked on the output budget.
- **What goes wrong:**
  1. `ask_cursor` queues DSR 6 behind the part of the write already emitted.
  2. Only new packets are held. `OutputDrained` keeps pumping the parked write, so more output reaches the terminal after the DSR, and the host's model moves with it.
  3. The CPR then reports where the terminal's cursor was *at the DSR*, and `place_cursor` moves the host's cursor back there.
- **Why it isn't parity:** conhost under ConPTY has no parked writes. A WriteConsole is emitted whole before the next API runs, so nothing can come between its DSR and the CPR.
- **Probe:** added to `output.rs` tests in a scratch clone. A 5×10 console, client 1 sends 4 × `RAW_WRITE` of 65,533 `x`, so 2 calls park. Resize to 4 rows, then client 2 calls GetConsoleScreenBufferInfo (held). The terminal answers `ESC[4;7R`, then one drain completes the parked writes.
  - Before the CPR, host and terminal agree at **(2,3)**.
  - After it, the host is at **(6,3)** while the terminal stays at (2,3), and the held reply reports (6,3).
- **Effect:** the resync creates the very drift #1375 fixes, and it persists. The host stays Clean, so PSReadLine's next prompt redraw lands 4 columns off.
  - Example: a parallel build in rusty_term, where several processes write while one queries the buffer (e.g. cargo for its progress width), with a window resize during it.
  - The same mechanism also applies, source-traced only, to cooked-read echo of keys typed during the round trip.
- **Docs this makes false:** the V3 row ("so absolute positioning lands on the terminal's rows"), the §5.7 bullet list and the change fragment.
- **Fix:** while `Asked`, treat any output the host emits after the DSR as making the answer stale, then re-ask or discard it (e.g. set `stale: true` in the output path). The other option is not to pump parked writes or echo until the wait ends.
- **Regression test:** a core `Event` test like the probe. It asserts that the host's cursor equals the terminal Grid's cursor after the CPR; it is red at head.

### F2 (P2): provenance. `sync.rs` is not listed in `THIRD_PARTY_NOTICES.md`.

- **Where:** `src/console/sync.rs:248-254`, and `THIRD_PARTY_NOTICES.md`, which this PR doesn't change.
- **Problem:** `sync.rs` says its behaviour follows `screenInfo.cpp`, `ApiDispatchers.cpp` and `InputStateMachineEngine.cpp`. It carries the Microsoft MIT notice and says "see THIRD_PARTY_NOTICES.md", but the notices list has no `src/console/sync.rs` entry. It also doesn't list `screenInfo.cpp` among the sources.
- **Fix:** add the entry.
- **Regression check:** there is no natural test layer. A CI or docs check that every file carrying the Microsoft notice is listed in the notices would go red.

### F3 (P2): no test that the console recovers when the terminal never answers DSR 6.

- **Where:** `src/runtime.rs:686-688, 721-724, 992`.
- **Why it matters:** `sched::read_admitted` refuses every packet while `awaiting_cursor`. Only the runtime's `cursor_until` timer ends the wait, so if `AwaitCursor` were mishandled, a terminal that never answers would stall every client for good.
- **What exists:** the core test `with_no_answer_the_model_is_reported` injects `CursorWaitExpired` by hand. The `own_pty.rs` `Terminal` always answers.
- **Unbacked claim:** the change fragment says a silent terminal costs 500 ms, and no test backs it.
- **Fix:** add a Windows `own_pty.rs` test whose terminal drops DSR replies. After a resize, a GetConsoleScreenBufferInfo from the probe should return within about 500 ms plus slack, and later calls without waiting.

## Design questions

- **A late CPR becomes a keystroke.** §5.7 says "a CPR outside a wait is input, as before". If the CPR arrives after the 500 ms timeout, `ESC[r;cR` decodes as F3 with modifiers from `(c−1)&7` (`input.rs:465-497`).
  - Example: at column 10 that is Shift+F3, which in PSReadLine's Windows mode is CharacterSearchBackward and eats the user's next key.
  - I don't know whether conhost still captures the next CPR after its timeout; I couldn't check the source.
  - Probe: on Windows under ConPTY, delay the terminal's CPR by more than 500 ms and log what ReadConsoleInput returns.

## Optional improvements

- Continuous drag-resizing re-asks on every stale CPR, so a held call can wait for the whole drag. The design records this; a total cap (e.g. 500 ms from the first ask) would bound it.

## Failure classes (step 2)

| Class | Result |
|---|---|
| Containment | Ruled out. A short descriptor or wrong handle is answered at once (`bad_calls_fail_without_waiting`). The CPR parse rejects malformed sequences, and `Grid::set_cursor` clamps values out of range. |
| Retained memory | Ruled out. The runtime admits no packet while waiting, so at most one held call exists, its descriptor at most `WRITE_BACK_CAP`. It counts in `waiting()`. |
| Amplification | Ruled out. A CPR answers at most the one held call, and the DSR is 4 bytes per ask. |
| Boundaries | Ruled out. Slices keep the decoder's state (`InputMore`, ESC-end tracking in `take_input`), so a CPR split at the 16 KiB slice decodes whole. |
| Custody | Ruled out. No new process or server-handle paths. `close` drops held calls along with reads and writes. |
| Ordering (new) | **F1.** |

## Tests (step 4)

- I ran `v3_the_cursor_resyncs_from_the_terminal_after_a_resize` at the base SHA: it fails ("held for the CPR", status 0), so it does guard the change.
- The `sync.rs` and `sched` tests use APIs this PR adds, so they can't compile at base.
- The timer path has no test (F3).

## Checks run

- `cargo test --offline -p rusty_conhost` at head, in a scratch clone with the build directory outside the reviewed tree: **pass** (293 lib tests, 7 bench, 0 own_pty on Linux).
- `cargo clippy --offline -p rusty_conhost --all-targets --features fuzz -- -D warnings`: **pass**, with a forced recheck of the crate.
- `python3 .github/scripts/changes.py check`: **pass** (613 fragments ok).
- Probe for F1: **executed**, it fails as described.

## Validation gaps

- **conhost source:** none of the conhost citations are verified, because GitHub is blocked. The gaps are:
  - whether the DSR is sent at the resize or at the next GetConsoleScreenBufferInfo;
  - whether capture survives the timeout;
  - whether conhost clamps the reported position to the viewport.
- **Windows-only code:** `runtime.rs` and `own_pty.rs` only compile on Windows, so neither clippy nor the tests covered them. That includes `a_client_positioning_from_the_cursor_follows_the_terminal_after_a_resize` and the probe's `mark` command.
- **CI:** I didn't see CI results for this head.

## Verdict: **changes required**

F1 (P1), F2 (P2) and F3 (P2) all block.
