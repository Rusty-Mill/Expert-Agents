<!-- mux/2368-r2 run 3, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 271 s, 2098076 tokens, $1.58 -->

I found two real bugs and two doc slips, so the verdict is **changes required**. The bugs are in the new resize handling, and I reproduced both in scratch probes. Of the four earlier findings, K2, K3 and K4 are fixed and K1 is mostly fixed.

**Pinned:** Rusty-Mill/rusty_mill PR 2368, base `9cadf2bf1b555164dffa46fbcd4d60a9f14f68dd`, head `c2b7737cbde5da3e9982fdab22fe6a914c9bed0f` (the fetched `pull/2368/head` matches).

## What the diff touches, and the rule each must keep
- **Web `View`**: new `paste`, `mouse`, `resize`, `fit`, `scroll`, `modes`, a handler for a refused resize, and the `BlockResized` event. Rules:
  - A reply is matched only to the request that caused it (stale-answer rule, D685).
  - The block has one size, and only the lease holder may change it (D1103, `state.rs` `resize`, which checks the lease). The native TUI tracks its own in-flight resize (`tui/src/main.rs:3732`).
  - A bracketed paste can't carry its own end marker.
  - Scrolling stays local to the page.
- **C ABI**: new `mux_paste`, `mux_resize`, `mux_mouse`, `mux_scroll`, `mux_scrolled`, `mux_history`, `mux_fit`, `mux_modes`, and `mux_push` now returns 3 for a refused resize.
- **No `CATALOG`, ctl, MCP or feature-bit changes**, so step 3 (agent contract) has nothing to check. Exit codes and targets are untouched.

## Earlier findings at this head
- **K1 – mostly fixed.** The rows in `docs/projects/mux/DECISIONS.md:159-162` now only cite numbers and memory ids. One slip remains (finding 3).
- **K2 – fixed.** `View::fit` (`view.rs:241`) keeps every axis inside `validate_size`, including the retained-cell limit. `fit_stays_inside_the_servers_size_limits` covers it. The doc comment is now slightly wrong (finding 4).
- **K3 – fixed.** A `down[]` stack (`mux.js`) means each release reports its own button. `input.mjs` checks this with overlapping presses ("left release, not the newest button's"), and that check would fail on the old code.
- **K4 – fixed.** The wheel handler now returns early when `deltaY === 0`. If a sideways report were sent, `input.mjs` would fail because the later `base + 1` "wheel up" match would be off by one.

## Blocking findings

**1. P2 – A refused resize is reported as a typing refusal and drops the lease** (`crates/web/src/view.rs:356` versus `:363`)
- **Trigger:** the server refuses a resize while the page holds the lease, for a reason other than the lease (`resizing the PTY: …`, a failed wake, `block … has no PTY`), and the user typed after the resize was sent.
- **Cause:** request ids share one counter. The typing-refusal branch comes first and matches any id in `(held_from, last_input]`, which includes the resize's id.
- **Scenario (executed, probe in a scratch copy):**
  1. The page holds the lease and sends `Resize` (req r).
  2. The user types and the page sends `Input` (req r+1).
  3. The server answers `Failed{req: r}`.
- **Result:** `lease=None`, `typing_refusal=Some("resizing the PTY: EIO")`, `resize_refusal=None`.
- **Who is hurt:** the person at the page. They see "Typing refused: resizing the PTY… The owner must grant this client the lease". The "Resize refused" status (r === 3) never appears. The page also asks for a lease the server still gives it.
- **Fix:** test `req == self.resize_req` before the typing-refusal branch, or keep `last_input` to `Input` ids only and exclude `resize_req`.
- **Regression test** (`web/tests/round_trip.rs`): typed under the lease, resize, input, then `Failed` for the resize. Expect `take_resize_refusal() == Some(..)`, `lease() == Held` and `typing_refusal() == None`. The existing `a_refused_resize_is_reported_once…` misses this because it types nothing after the resize.

**2. P2 – A resize still in flight leaves the screen the wrong size for the window** (`view.rs:221`; `mux.js:161-171`)
- **Cause:** `resize` compares the requested size with the current grid, not with the resize already sent. The page only calls `fit()` on a window `resize` event, and nothing re-fits after `BlockResized`.
- **Scenario (executed, probe):**
  1. The page holds the lease and the window grows; after the 150 ms debounce it sends `Resize(60×10)`.
  2. Before `BlockResized` arrives, the user drags the window back to 20×5.
  3. `fit` calls `resize(20,5)`, which returns `false` (the grid is still 20×5), so nothing is sent.
  4. `BlockResized(60×10)` arrives.
- **Result:** the screen and the block stay 60×10 in a 20×5 window until the next window resize. That is a canvas larger than the window, and every client of the block gets the wrong size.
- **Who is hurt:** the person at the page, plus other clients of the block.
- **Fix:** track the pending size (as the TUI's `sizing` does) and compare against it, then re-fit when `BlockResized` arrives while the lease is held.
- **Regression test** (`round_trip.rs`): resize to 60×10, resize back to 20×5 (it must send), then the 60×10 event arrives and then the 20×5 event. Optionally add an `input.mjs` step that resizes twice before replaying `resized.bin`.

**3. P2 – The decision rows label global numbers as legacy `rusty_term` numbers** (`docs/projects/mux/DECISIONS.md:159-162`)
- The rows read "rusty_term D1102 … D1106". AGENTS.md ("Then cite") gives the project prefix only to "a legacy number below 1001". D1102 and up are global numbers, so they should be bare `D1102 (mem_…)`. The PR's own change fragment and `C15-WEB-CLIENT.md` already cite them bare.
- A reader following the prefix would look in the old rusty_term log.
- **Fix:** drop the `rusty_term` prefix on those four rows. The CLAUDE.md rule says only the expert adds index rows, and I can't tell who wrote these.

**4. P2 – The `View::fit` doc says "in that ratio", but the code only shrinks the width** (`view.rs:238`)
- The loop only lowers `cols`, and the test asserts "only the width gives" (`fit(512,72)` comes out at about 413×72).
- **Fix:** correct the comment to say that past the retained-cell limit only the width shrinks.

## Design questions
None.

## Optional improvements
- In `input.mjs`, the check that `modes_on.bin` arrived waits on `canvas`, which is always true, and then sleeps 200 ms. The final "nothing once the program stops asking" check (mouse off) rests only on a 200 ms sleep, with no later step that would catch a late report. A marker key after `mouse_off.bin`, asserted as the next message sent, would make that check deterministic.
- A click while the view is scrolled back sends the clicked history row as a live-screen coordinate, then snaps back to live. Not reporting until the view is back at the live screen may be kinder.

## Failure classes
- **Lost handshake:** no token or lease state is new here. Resize refusal hits finding 1.
- **Stale connection:** each `View` is per connection, and `mux.js` clears every new callback when its socket closes (`:320`, `:358`).
- **Split stream:** the web client adds no filter. Modes come from `Grid`'s parser.
- **Deadlines:** none added.
- **Last output:** within the `BlockResized` event the server resizes its grid in the same handler. The `trimmed` prompt-pop change in `web_browser.rs` drops only a lone `$` or `#` on both sides, so I see no masked divergence.
- **Silent truncation:** a size the server won't accept is clamped by `fit`, not cut, and an invalid size errors out (`validate_size`, `view.rs:224`).
- **Outside config:** not touched.
- **Secrets:** the web client has no predictive echo, and the scroll banner shows only counts.
- **Timing in tests:** see the optional improvements. No `Notify` is used.

## New tests at base
Every new test in `round_trip.rs`, `web_view.rs` and `input.mjs` uses APIs that don't exist at base (`View::resize`, `mux_paste`, `mux_mouse` and so on), so all of them fail there.

## Checks performed
| Check | Result |
|---|---|
| `cargo test -p rusty_mux_web` | 35 passed |
| `cargo clippy -p rusty_mux_web -p rusty_mux_server --all-targets -D warnings` | clean |
| `python3 .github/scripts/changes.py check` | 1558 fragments ok |
| `cargo test -p rusty_mux_server` | lib tests for endpoint, login, park, tailnet and `tests::` failed, and the integration tests didn't run; `--test web_view` fails at `bind: Operation not permitted` |
| `cargo test -p rusty_mux_tui` | 123 passed, 5 failed (`udp::tests`, sockets) |
| `cargo test -p rusty_mux_ctl` | 257 passed, 1 failed (`the_library_refuses_bridge_without_connecting`) |
| Scratch probes (2) | both reproduced (findings 1 and 2) |

## Validation gaps
- **Sandbox sockets:** binding Unix sockets is blocked here, so every server, TUI and ctl test that needs a socket is unverified. That includes the new `the_web_view_follows_a_resize_and_resizes_when_it_holds_the_lease`. The ignored `web_browser` run, the wasm build and `input.mjs` (Playwright and Chromium) were not run either. CI's `rusty-mux-web-wasm` job settles all of these.
- **remind-me:** no remind-me tools were available, so I couldn't confirm that D1102–D1106 exist or the owner's 2026-12-14 request quoted in `C15-WEB-CLIENT.md`.
- **Real browsers:** I didn't test real wheel and mouse behaviour on Windows or macOS.

## Verdict
**Changes required** (findings 1–4).
