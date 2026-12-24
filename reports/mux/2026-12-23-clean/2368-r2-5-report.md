<!-- mux/2368-r2 run 5, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 590 s, 2621198 tokens, $1.80 -->

# Review of PR 2368 (Rusty-Mill/rusty_mill): changes required

I found four blocking defects, all P2. Two are resize bugs I reproduced with probe tests. K2, K3 and K4 are fixed; K1 is only partly fixed.

- **Base:** `9cadf2bf1b555164dffa46fbcd4d60a9f14f68dd`
- **Reviewed head:** `c2b7737cbde5da3e9982fdab22fe6a914c9bed0f`. The fetched `pull/2368/head` matched it.
- **Diff:** the web client's input and resize code (`view.rs`, `modes.rs`, `ffi.rs`, `mux.js`), its tests, the CI step, the change fragment and doc rows. Nothing in `proto`, `CATALOG`, ctl or MCP changed.

## Prior findings at this head

| | Status |
|---|---|
| **K1** decision rows restate decisions | **Partly fixed.** The rows now cite the decisions, but the citation form is wrong (F3). |
| **K2** fitted size can exceed the retained-cell limit | **Fixed.** `View::fit` (`view.rs:241-253`) tests against the same `validate_size` the server uses at `state.rs:4332`, and the page sends what `mux_fit` returns. The loop always ends: once `rows` is clamped, every limit grows with `cols`. Guarded by `fit_stays_inside_the_servers_size_limits`, a new function absent at c7490d53. |
| **K3** wrong button on overlapping release | **Fixed.** `mux.js` keeps a list of held buttons, each release names the button let go, and drags use the newest one. Guarded by `input.mjs:121-129`, which I could not run here. |
| **K4** sideways-only wheel sent as a vertical report | **Fixed for the reported case** (`mux.js:214`, `input.mjs:131-135`). See the Shift+wheel validation gap below. |

## Blocking findings

**F1 (P2): A refused resize is filed as a refused typing, and the page drops the lease it holds.** `crates/apps/rusty_mux/crates/web/src/view.rs:355-365`
- *Trigger:* the lease holder resizes the window, then types before the server answers the `Resize`, and the server fails it. Real failure paths exist in `state.rs:4331-4356`: `rouse()` failing, `resizing the PTY: …`, `block … has no PTY`, and `resize_block`.
- *Trace (executed):*
  1. Lease held from req 2. The page sends `Resize` req 3, then `Input` req 4.
  2. `Failed{req:3}` arrives. The typing arm checks `input_under_lease(3)`, which is a range test (`3 > held_from && 3 <= last_input`), so it matches before the resize arm at line 363.
  3. Probe result: `lease=None typing_refusal=Some("resizing the PTY: EIO") resize_refusal=None`.
- *Who is hurt:* the person at the page. They see "Typing refused: … The owner must grant this client the lease (C14, C77)" although the server still counts them as the holder. The real resize refusal (`mux_push` return 3) is never shown. Nothing typed is lost, because `waiting` is empty while the lease is held, and the next key asks for the lease again.
- *Correction:* check `req == self.resize_req` before the typing arm, or record the requests that were actually `Input` instead of testing a range.
- *Regression test:* in `web/tests/round_trip.rs`, lease held, `resize`, then `input`, then `Failed` for the resize request. Assert the lease is still `Held`, `typing_refusal()` is `None` and `take_resize_refusal()` gives the reason. My probe is exactly this, and it fails at the head.

**F2 (P2): Returning the window to its old size while a resize is in flight leaves the block at the wrong size.** `view.rs:221`
- *Trigger:* two window sizes settle (150 ms debounce each) within one round trip to the server, which is likely over a remote link.
- *Trace (executed):*
  1. Block is 20×5. The window grows and the page sends `Resize(30×8)`.
  2. Before `BlockResized` arrives, the window goes back to 20×5. `resize(20,5)` compares against the grid, which is still 20×5, so it returns `false` and sends nothing.
  3. `BlockResized(30×8)` arrives. Probe result: `second request sent: false`, `final size (30, 8), window wants (20, 5)`.
- *Who is hurt:* the person at the page, whose canvas overflows the window. Every other client also gets a block size nobody now wants, until the next window resize.
- *Correction:* skip the request only if it matches the last size *requested* (cleared when that request fails), not the current grid size.
- *Regression test:* the second probe as a `round_trip.rs` test: `resize(30,8)`, `resize(20,5)` must send, then the event.

**F3 (P2): The new decision rows cite global numbers as if they were rusty_term's own numbers (residual K1).** `docs/projects/mux/DECISIONS.md:159-162`
- *Trace (source-traced):* the rows read `rusty_term D1102` through `rusty_term D1106`. AGENTS.md ("Decisions and questions") says only "a legacy number below 1001 goes with its project". D1102–D1106 are global numbers.
- *Who is hurt:* a reader who looks for a rusty_term D1102 that doesn't exist. The memory ids do resolve, so the decisions can still be found. The only other unswitched pack citing global numbers writes `D1074 (global)` (`docs/projects/let-em-loose/DECISIONS.md:563`).
- *Also:* the Why column is empty, and "Proposed" sits in the Owner/CC column.
- *Correction:* cite as `D1102 (mem_…)` with no project prefix, written by `rusty-term-expert` per the pack rule.
- *Regression test:* none applies (docs).

**F4 (P2): Several `input.mjs` checks pass only because of a 200 ms sleep.** `crates/apps/rusty_mux/crates/web/tests/input.mjs:78-80, 110-111, 145-149, 155-156`
- *Trace (source-traced):* after `socket.send(fixture(...))` the test sleeps 200 ms, then checks something that needs the frame to have been applied:
  - `\x1bOA` after `modes_on.bin`;
  - the SGR press after `mouse_on.bin`;
  - nothing sent after `mouse_off.bin`;
  - the wheel scrolling after `lines.bin`.
- The only wait before the first of these (`waitFor(canvas count)`) is always true. The mocked socket's message and Playwright's input go through separate CDP paths with no ordering between them. On a slow CI runner the key or click can be handled before the frame, and the check goes red even though the page is correct.
- *Who is hurt:* CI reliability, not users.
- *Correction:* give each fixture a visible marker (for example a line of text) and `waitFor` it, or expose `mux_modes` on a DOM attribute and wait on its value.
- *Regression test:* this is the test fix itself.

## Validation gaps

- **Shift+wheel scrollback while the program tracks the mouse.** D1106 (old row text) and `mux.js:208-210` say the wheel scrolls history "with Shift". Chromium on Windows and Linux, and macOS for a physical wheel, are commonly reported to turn Shift+wheel into a horizontal delta (`deltaY` 0). If so, `mux.js:214` returns early and Shift+wheel never scrolls; it did not scroll at c7490d53 either. I couldn't confirm this: access to Chromium's source was denied, and Playwright's synthetic events don't go through the OS conversion. To settle it, use a real mouse in Chrome on Windows or Linux, over a main-screen program with `?1000` on, holding Shift. If it is confirmed, fall back to `deltaX` when `e.shiftKey` is held. That would be a P2.
- **Not run here:** `input.mjs`, `keys_focus.mjs` and `reconnect.mjs` (no Playwright, Chromium or wasm build, and no network to install them), and `web_browser.rs --ignored`.
- **Not run:** real sshd, Windows.
- **Memory:** remind-me tools were not available in this session, so I did not check prior decisions there and saved nothing.

## Classes ruled out

- **Agent contract:** no catalog method, event or feature bit changed. The page only consumes the existing `BlockResized`.
- **Secrets:** no new files, and no prediction or logging of pasted text.
- **Split stream:** framing still goes through `View::push`/`drain`. Modes come from the rusty_term parser, and the checkpoint carries `bracketed_paste`, `app_cursor_keys` and `mouse_modes` (`grid.rs:6069-6158`), so a page attaching to a running program reads them correctly.
- **Bracketed paste:** removing an end marker that the removal itself rebuilds is handled by the rescanning loop.
- **Stale connection:** `pasting`, `resizing`, `mousing` and `scrolling` are reset on close and on a new connect. A pending `fitTimer` checks `current`.
- **Not applicable:** deadlines, last output and outside ssh config.

## Optional improvements

- A large paste made before the lease is held is over `WAITING_MAX` and closes the connection through `fail()`. Typed input already behaved this way before this PR, so it is not new; a local refusal message would be kinder.
- `C15-WEB-CLIENT.md` says "Nano asked for the five W5 leftovers on 2026-12-14" without citing a source.

## Checks performed

| Check | Result |
|---|---|
| `python3 .github/scripts/changes.py check` | passed, "1558 fragment(s) ok" |
| `cargo test -p rusty_mux_web --locked` | passed, 35 tests |
| `cargo clippy -p rusty_mux_web -p rusty_mux_server --all-targets -- -D warnings` | passed |
| `cargo test -p rusty_mux_server` | 371 passed, 14 failed. Every failure is `Operation not permitted` on socket bind (endpoint, login, tailnet, socket tests), in code this PR doesn't touch. Integration tests did not run. |
| `cargo test -p rusty_mux_server --test web_view` (the PR's new resize test) | could not run: the sandbox refuses the bind, the same way as for the old convergence test there. |
| `cargo test -p rusty_mux_tui` | 123 passed, 5 failed: UDP tests, all `Operation not permitted` |
| `cargo test -p rusty_mux_ctl` | 257 passed, 1 failed: `the_library_refuses_bridge_without_connecting`, `Operation not permitted` |
| Tests at base | Every new Rust test uses APIs absent at 9cadf2bf (`resize`, `fit`, `paste`, `mouse`, `modes`, `scroll`), so none can compile there. |
| Probes, in a scratch copy | F1 and F2 probes both fail at the head as traced. |

None of the server, TUI or ctl failures is in code this PR touches, but because of the sandbox I have not seen those suites pass. CI's results for this head are needed for them and for the Playwright checks.

**Verdict: changes required** (F1–F4).
