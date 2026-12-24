<!-- mux/2368-r1 run 1, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 365 s, 2915667 tokens, $2.00 -->

I found four defects (one P1, three P2), so the verdict is **changes required**. Two of the defects were reproduced in a probe; the other two come from reading the source. Several required checks could not run in this sandbox (listed below).

**Repository:** Rusty-Mill/rusty_mill · **PR:** 2368 · **Base:** `9cadf2bf1b555164dffa46fbcd4d60a9f14f68dd` · **Reviewed head:** `c7490d53fc050d65e95f2739cccadbfd8f95e570`. The fetched `pull/2368/head` matches the head SHA.

**Scope.** This PR is the C15 web-client follow-ups (card #284: D1102, D1103, D1104, D1106), not the Phase 3 SSH work. It changes no catalog method, `schema.rs` or ctl/MCP surface, and adds no wire message. It touches:
- the existing `Resize` request and the `BlockResized` and `Failed` handling in the page's `View`;
- the page's input, mouse, paste and scroll paths;
- new C ABI exports.

## Invariants (step 1)

- **Modes (D1102, D1104).** The page's modes must equal the block's, including after a fresh checkpoint. **Holds:** `app_cursor_keys`, `bracketed_paste` and `mouse_modes` are in the checkpoint; only `view_offset` is left out ("client viewport", `rusty_term/core/src/checkpoint.rs:984`).
- **Resize (D1103).** Only the lease holder resizes, and the screen follows `BlockResized` at its place in the stream. **Holds:** the server checks the lease (`state.rs:4334`, `mux.rs:780`); the page copies the TUI's handler (`tui/src/main.rs:1568-1576`).
- **Mouse (D1104).** Reports go out only at the level the program asked for, in its encoding, matching the GUI. Motion never takes the lease. **Holds,** except the wheel (F1).
- **Paste (D1102).** The pasted text can never contain `ESC[201~`. **Holds:** removal repeats until none is left, and a test covers the case where removing one marker would form another.
- **Scrollback (D1106).** Purely local, and typing returns to the live screen. **Holds,** except a click while scrolled (F3).
- **mosh / tmux.** No comparison needed: no prediction or roaming state is touched, and tmux's `-CC` mode leaves mouse encoding to its client.

## Blocking findings

**F1 – P1 – The wheel sends steps to the program that the user didn't make.** `crates/apps/rusty_mux/crates/web/www/mux.js:215`
- **Trigger:** any wheel event over a program with mouse tracking on, Shift up (*source-traced*).
  - `report(e, 0, e.deltaY < 0 ? 4 : 5)` turns every event into exactly one step. A horizontal-only event (two-finger sideways swipe, tilt wheel: `deltaY === 0`) becomes a **wheel-down**.
  - A trackpad sends many small pixel-delta events per gesture, and each one becomes a full step, so the program scrolls far more than the gesture.
- **Contrast:** the GUI, which D1104 names as the model, adds up fractional deltas and sends nothing while the total is under one line (`rusty_term/src/gui/window.rs:8253-8266`).
- **Who is hurt:** the person at the terminal. vim, less or an htop/mc list moves (selection included) without their intent.
- **Correction:** keep a running total of `deltaY` (pixels / `cell.ch`, or lines for `deltaMode` 1). Send one report per whole line, and none when `deltaY` is 0.
- **Regression test** (in `input.mjs`): with `mouse_on.bin` playing, dispatch `WheelEvent({deltaY: 0, deltaX: 40})` and `WheelEvent({deltaY: 4})` × 3. Assert nothing is sent. At the base this test cannot run at all (no mouse reporting exists there).

**F2 – P2 – A refused `Resize` drops the lease on the page and shows the wrong message.**
- **Where:** `mux.js:163-166` (`fit` clamps only to 4096 per axis); `crates/apps/rusty_mux/crates/web/src/view.rs:218` and `:247`/`:323`.
- **Executed** (scratch probe outside the tree, `probe_refused_resize_after_typing_drops_the_lease`):
  1. The page holds the lease, and the window is about 5000 CSS px wide (an ultrawide monitor, or 33–40 % zoom on a 1920 px screen), so about 500×60 cells.
  2. That passes the page's clamp, but the server's `validate_size` refuses more than 4194304 retained cells (`proto/src/checkpoint.rs:20`).
  3. The user types before the `Failed` arrives. The resize's request number now falls inside `input_under_lease`'s range, so the page sets `lease = None`.
  4. `mux_push` returns 2, and the status reads "Typing refused: terminal dimensions exceed … The owner must grant this client the lease". That is false: the server still has this page as holder.
  5. If the user doesn't type first, the refusal is silently ignored and the window never fits.
- **Who is hurt:** the person at the page.
- **Correction:** clamp `fit()` to `validate_size`'s limits (or call it from wasm). Remember the `Resize` request number and handle its `Failed` separately, without touching the lease.
- **Regression test:** the probe above, added to `web/tests/round_trip.rs` and asserting `Lease::Held` and no typing refusal.

**F3 – P2 – A click while scrolled into history is reported at a line the program isn't showing.** `view.rs:189`
- **Trigger:** a program that tracks the mouse on the main screen (e.g. fzf `--height`), the user Shift+wheels into history, then clicks without Shift.
- **Executed** (`probe_mouse_press_while_scrolled_reports_the_viewport_row`):
  1. The user sees `["l6".."l10"]` and clicks row 0 (the line `l6`).
  2. The page sends `ESC[<0;1;1M`.
  3. Then `input()` returns the view to live, where row 1 is `l9`. The program acts on a line the user never clicked.
- **Correction:** in `View::mouse`, when `view_offset > 0`, return to the live screen and send no report (or refuse the report while scrolled).
- **Regression test:** the probe, added to `round_trip.rs`.

**F4 – P2 – The new DECISIONS.md rows paste the full decision text.** `docs/projects/mux/DECISIONS.md:159-162`
- AGENTS.md ("Decisions and questions", "Cards: finality and citing"): an unswitched pack's file "stays only as an index whose new rows cite the global number, and its expert writes those rows". Separately, "never paste a decision's text into a card or a document".
- The mux pack is not in `packs.tsv`. Rows D1102–D1106 restate each decision in full.
- Earlier rows since 2026-12-07 (D680–D685) do the same, so this may be existing practice for the expert or owner to settle. It is still this PR's text.
- **Correction:** shrink the rows to number-only index rows, written by `rusty-term-expert`. The check is `changes.py`-style: no diff text beyond the D-numbers.

## Design questions
- A press or wheel step from a viewer asks for the lease (D1104). Over a mouse-tracking program the owner holds, every click by a guest triggers a "Typing refused" banner.
- The page only resizes on a later window change (D1103). After it gains the lease, or after a reconnect, it keeps the old size until the window moves.
- Shift+Home/End now scroll the page and no longer reach the program (D1106, per the hint text).

## Optional improvements
- `input.mjs:79` waits for a canvas that already exists, so that wait does nothing. Lines 80, 107, 111, 128, 131 and 138 are fixed 200 ms sleeps. These can only flake red, not pass falsely. Waiting on `mux_modes` through a test hook would be better.
- The hint in `index.html` says the wheel scrolls history; that's untrue while the program tracks the mouse unless Shift is held.
- `deltaMode` 2 (page) is treated as pixels.

## Failure classes (step 2)
- **Split stream:** ruled out. `View::push` and the shared engine hold partial frames and CSIs (existing any-split test).
- **Stale connection:** ruled out. Every new handler is rebound per socket and cleared on close or a new submit (`mux.js:314`, `:352`).
- **Lost handshake:** ruled out. No token or lease grant is added; a lost `BlockResized` is fixed by the checkpoint on reconnect.
- **Deadlines, last output, outside config:** not touched.
- **Silent truncation:** pre-existing. Pastes over 64 KiB while asking for the lease close the socket, as typing already did.
- **Secrets:** nothing new is drawn, logged or written. Hidden-prompt input never reaches history, and the fixtures hold only test bytes.
- **Agent contract:** no catalog, exit-code or event change.
- **Tests at base:** every new Rust test and `input.mjs` fails at the base, since `View::resize/paste/mouse/scroll/modes` and `mux_*` don't exist there (checked with `git show`). Shift+wheel scrolling under tracking and the wheel deltas have no test (part of F1).

## Checks
| Check | Result |
|---|---|
| `cargo test -p rusty_mux_web --locked` | 33 passed |
| `cargo test -p rusty_mux_server --test web_view` | **not run:** the sandbox forbids AF_UNIX sockets (EPERM, confirmed with a Python probe) |
| `-p rusty_mux_tui`, `-p rusty_mux_ctl` | not run (same reason); the PR doesn't touch either |
| `cargo clippy -p rusty_mux_web -p rusty_mux_server --all-targets -- -D warnings` | clean |
| `cargo fmt --check` (both crates) | clean |
| `python3 .github/scripts/changes.py check` | 1558 fragments ok |
| `node --check` on `mux.js` and `input.mjs` | ok |
| Scratch probes (2) | both reproduce F2 and F3 |

Cargo's default target directory is read-only here, so builds used `CARGO_TARGET_DIR=$TMPDIR/target`.

## Validation gaps
- `input.mjs` and the wasm build are unrun: there's no Chromium/Playwright and no `wasm32` target here.
- `web_view.rs` against a real server is unrun (see the table).
- With a physical mouse in Chrome or Firefox on Windows/Linux, log `WheelEvent` for Shift+wheel. If the browser moves the delta into `deltaX`, Shift+wheel scrollback over tracking programs does nothing, because `mux.js:216` reads only `deltaY`.
- remind-me isn't available to me, so I couldn't confirm D1102–D1106 or Nano's 2026-12-14 request, and nothing was saved to memory.
- Windows wasn't tested.

**Verdict: changes required.**
