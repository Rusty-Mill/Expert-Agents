<!-- mux/2368-r2 run 4, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 193 s, 1280825 tokens, $1.10 -->

I found one new blocking defect and one leftover from the earlier findings, so the verdict is **changes required**. The previous review's four findings are otherwise fixed. I could not run the two server tests or the browser test here, so the browser-side fixes are checked by reading the code only.

**Repository:** Rusty-Mill/rusty_mill, PR #2368
**Base:** `9cadf2bf1b555164dffa46fbcd4d60a9f14f68dd`
**Head reviewed:** `c2b7737cbde5da3e9982fdab22fe6a914c9bed0f` (the fetched `pull/2368/head` matches)

The PR adds five follow-ups to the mux web client: application cursor keys, bracketed paste, window resize, mouse reporting and scrollback. It adds no catalog methods, feature bits or ctl/MCP surface. Messages it touches: `Resize` / `Failed` / `BlockResized`, `Input` for mouse and paste bytes, and `AcquireLease`.

## Prior findings at this head

- **K1, decision rows restated the decisions:** mostly fixed. The rows at `docs/projects/mux/DECISIONS.md:159-162` are now title-and-number index rows with memory ids. What's left is B2 below.
- **K2, fitted size could exceed the retained-cell limit:** fixed.
  - `View::fit` (`web/src/view.rs:575-587`) now narrows the width until `validate_size` accepts the size, and the loop ends because width 1 is always accepted.
  - The page sends the fitted size (`mux.js:875-876`), and `View::resize` checks it again before sending.
  - It is covered by `fit_stays_inside_the_servers_size_limits`.
- **K3, wrong button on release when presses overlap:** fixed in the code. The mouseup handler (`mux.js:833-838`) reports the button actually released, and drags use the newest button still held. `input.mjs` checks left-down, right-down, left-up, right-up, but I could not run it.
- **K4, a sideways-only wheel sent a vertical report:** fixed. The wheel handler (`mux.js:848`) returns early when `deltaY === 0`. `input.mjs` checks this; not run.

## Blocking findings

**B1 (P1): a second window change is lost while the first resize is in flight, and the block stays at the wrong size for every client**
- **Where:** `crates/apps/rusty_mux/crates/web/src/view.rs:555` and `crates/apps/rusty_mux/crates/web/www/mux.js:802-805`.
- **Trigger:** the window changes twice within one server round trip, after the 150 ms debounce. Examples: maximize then restore, or a tiling window manager snapping a window.
- **Cause:** `resize` compares the request with the *current screen* (`self.size() == (cols, rows)`), not with the size it last asked for.
- **Scenario (executed):** the page holds the lease and the screen is 20×5.
  1. The window shrinks, so the page sends `Resize` 30×8.
  2. Before the server's `BlockResized` arrives, the window goes back to 20×5. `resize(20,5)` sees the screen is still 20×5 and sends nothing.
  3. `BlockResized` 30×8 arrives and the screen becomes 30×8.
  4. `fit()` runs only on the window's `resize` event, so nothing asks again.
- **Result:** the person's window is 20×5, but the block, and so every attached client, stays 30×8 until the next window change.
- **Probe output:** `PROBE second request sent: false; screen now (30, 8), window 20x5` (scratch probe `probe_resize_back_while_one_is_in_flight`).
- **Native client for comparison:** the TUI avoids this. It tracks the size it last asked for (`sizing`, `tui/src/main.rs:1370`, checked at `:3732`), clears it on `BlockResized` (`:1575`), and fits again every frame.
- **Required correction:**
  - Keep the size last asked for and compare against that, not the screen.
  - When `BlockResized` arrives while the page holds the lease and the window differs, fit again (for example, `paint` or the push handler calls `fit()`).
- **Regression test:** the probe above, added to `web/tests/round_trip.rs`. Also an `input.mjs` step: resize the viewport, resize it back before sending `resized.bin`, then expect a second `Resize`.

**B2 (P2): the decision rows label global numbers as `rusty_term` legacy numbers**
- **Where:** `docs/projects/mux/DECISIONS.md:159-162`.
- **Problem:** the rows read `rusty_term D1102`, `D1103`, `D1104`, `D1106`. AGENTS.md ("Decisions and questions") gives a project prefix only to legacy numbers below 1001. Numbers of 1001 and up are global, which other packs mark as `D1074 (global)`.
- **Who is hurt:** a reader looks for D1102 in rusty_term's legacy log, where it isn't. The PR's own `C15-WEB-CLIENT.md` and change fragment cite the same numbers without the prefix.
- **Required correction:** cite them as `D1102 (mem_…)`, without `rusty_term`. The mux pack's expert should write that index row.

**B3 (P2): the browser test relies on sleeps before its positive checks**
- **Where:** `crates/apps/rusty_mux/crates/web/tests/input.mjs:81-83` and `:116-117`.
- **Problem:**
  - After `socket.send(modes_on.bin)`, the "wait" is `waitFor(canvas count)`, which is always true, followed by a fixed 200 ms sleep before `ArrowUp`.
  - `mouse_on.bin` likewise gets only a 200 ms sleep before the press.
- **Trace (source-traced):** on a loaded CI runner the frame reaches the page after the key or press. The page then sends `ESC[A`, or no report at all, and the test fails or hits its timeout, so it flakes.
- **Required correction:** wait for a marker. For example, `paint` could set a `data-modes` attribute from `mux_modes`, and the test waits until it equals the expected bits. The check that would catch this is the same test run under CPU throttling.

## Design questions

None the sources raise.

## Optional improvements

- While the view is scrolled into history, a mouse press is reported at a live-screen cell, not the history cell under the pointer, and the view then jumps to live. You could return to live before computing the cell, or not report while scrolled.
- A button released outside the browser window leaves it in `down`, so later motion reports as a drag.
- `C15-WEB-CLIENT.md:936` says "Nano asked for the five W5 leftovers on 2026-12-14" with no reference to where he said it. It should cite a card or message.

## Failure classes

- **Lost handshake:** the resize refusal is matched by request number. A lost `Failed` leaves the old size on screen, which is safe. The lost-reply resize path is B1.
- **Stale connection:** each socket's handlers are reset on close and on a new connect (`mux.js:908`, `:918`), so the old connection can't reach the new view. Ruled out.
- **Split stream:** the escape-sequence parsing reuses `View::push`/`AnsiParser`, and `paste_bytes` searches again after each removal, so a nested `ESC[20ESC[201~1~` cannot rebuild an end marker. Ruled out.
- **Deadlines:** nothing in the diff has a deadline. Not applicable.
- **Last output:** nothing in the diff closes a block or window. Not applicable.
- **Silent truncation:** a size the server would refuse is refused locally (`validate_size`), and a legacy-encoding cell past column or row 222 returns no report (as documented). Ruled out.
- **Outside config:** no ssh or files involved. Not applicable.
- **Secrets:** scrollback and paste stay local to the client and nothing is logged. Ruled out.
- **Timing in tests:** see B3.

## Checks

| Check | Result |
|---|---|
| `cargo test -p rusty_mux_web --locked` | 35 passed |
| `cargo clippy -p rusty_mux_web --all-targets -- -D warnings` | clean |
| `cargo clippy -p rusty_mux_server --tests -- -D warnings` | clean |
| `python3 .github/scripts/changes.py check` | 1558 fragments ok |
| `cargo test -p rusty_mux_server --test web_view` | could not run: sandbox refuses Unix-socket bind (`common/mod.rs:119`, EPERM), the existing test too |
| Probe B1 (scratch copy of the head) | red, as described |

**Validation gaps:**
- `web_view.rs` (the new resize test) needs a run outside the sandbox.
- `web_browser.rs` (`--ignored`) and `input.mjs` need the `wasm32` target and Playwright with Chromium, neither of which is installed here.
- I did not run `-p rusty_mux_tui` or `-p rusty_mux_ctl`, because the diff touches neither. Their tests also need sockets.
- Because the new Rust tests use APIs that don't exist at the base, they don't compile there. I could not run `input.mjs` at the base or at c7490d53.
- remind-me isn't available here, so I could not check the text of D1102–D1106. B1 was checked against the doc comments and the change fragment.

## Verdict

**Changes required.**
