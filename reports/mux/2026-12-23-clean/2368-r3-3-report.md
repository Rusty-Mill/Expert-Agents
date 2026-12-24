<!-- mux/2368-r3 run 3, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 488 s, 2879959 tokens, $1.75 -->

# Review of Rusty-Mill/rusty_mill PR #2368: C15 web client follow-ups (resize, mouse, bracketed paste, cursor keys, scrollback)

I found one blocking defect: a window resize sent while an earlier one is still on its way can be dropped, and the block then stays the wrong size. K1 from the last review is fixed. Verdict: **changes required**.

- **Base:** `9cadf2bf1b555164dffa46fbcd4d60a9f14f68dd`
- **Reviewed head:** `0d19e4ac16d941306515e1c618dfaec60d8fc275`. The fetched head matches, and the base is the merge base.
- **Note on scope:** this PR is Phase 4 web-client work (ROADMAP.md:82; card #284, C15-WEB-CLIENT.md:38-40), not the Phase 3 ssh work. The ssh-specific failure classes (outside config, tokens, ssh masters) are untouched by the diff.

## Prior finding K1: fixed
A refused resize sent between inputs is now matched to the resize before the lease's refusal arm (`view.rs:351-356`), so the lease is kept. `a_refused_resize_between_inputs_keeps_the_lease` (`round_trip.rs:1083`) guards it. I ran that test against c2b7737c's `view.rs` in a scratch copy and it fails there at `round_trip.rs:1102`. It passes at the head.

## Blocking findings

### R1 (P1): a resize asked for while another is in flight is dropped, leaving the block at the wrong size
- **Where:** `crates/apps/rusty_mux/crates/web/src/view.rs:221`, together with `crates/apps/rusty_mux/crates/web/www/mux.js:161-172`.
- **Trigger:** the page holds the lease, and the window returns to the block's current size before the server's `BlockResized` event for the earlier request arrives. Examples: maximise then restore, a window snap, or toggling devtools, on a link slower than the 150 ms debounce plus one round trip.
- **Cause:** `View::resize` compares the new size with the size the grid has now, not with a size already asked for. The page calls `fit()` only on the window's `resize` event, so nothing asks again once `BlockResized` lands.
- **Scenario (executed in a View probe; the page's part is source-traced):**
  1. The block is 20x5. The window grows, the page calls `fit()`, and `Resize(30x8)` goes out.
  2. The window goes back to 20x5 and `fit()` calls `mux_resize(20, 5)`. `self.size()` is still 20x5, so it returns 0 and sends nothing.
  3. `BlockResized(30x8)` arrives, the grid becomes 30x8, and `paint` grows the canvas to 30 columns.
  - Probe output: `second resize sent=false msgs=[] final size=(30, 8) (window is 20x5)`.
- **Who is hurt:**
  - The person at the page: the program lays out for a screen larger than the window, and the rows and columns past the window can't be seen. This lasts until they happen to resize the window again.
  - Every other client of the block: the block has one size, so they get the wrong size too.
- **How the TUI avoids it:** it keeps `sizing: Option<Size>` ("the size last asked for, until the block reports a resize", `tui/src/main.rs:1370`). Its `fit` runs every frame and compares against that (`main.rs:3732`), and it clears `sizing` on `BlockResized` (`main.rs:1575`).
- **Required correction:**
  - Keep the last size asked for in `View` and compare new requests against it, not against the grid's size. Clear it on `BlockResized` and on a refusal.
  - Have the page call `fit()` again when a `BlockResized` leaves the screen at a size other than the window's fit.
- **Regression tests:**
  - In `web/tests/round_trip.rs`: with the lease held, `resize(30, 8)` then `resize(20, 5)` must queue a second `Resize`. My probe `probe_window_returns_to_the_old_size_while_a_resize_is_in_flight` is that test.
  - In `web/tests/input.mjs`: `setViewportSize(500x400)`, back to 900x700 before sending `resized.bin`, then expect a second `Resize`.

## Design questions
- **No fit when the lease arrives** (`mux.js:157-159`, "only when the window changes (never at attach)"). Someone who resizes the window, then clicks and types, gets the lease but the block keeps its old size until the next window resize. The TUI resizes as soon as it holds the lease (`main.rs:3732`). The PR settles this under D1103, but remind-me isn't available here, so I couldn't read D1103's text. This is a question for the owner, not a finding.

## Optional improvements
- In `input.mjs:79-80`, the `waitFor` on the canvas count is always true, and the real wait is a fixed 200 ms sleep. Lines 111, 146 and 156 are the same pattern. On a slow runner this can flake red, though it can't pass falsely: each "nothing sent" check is backed by a later index-based `typed(n)`. A marker the page exposes, such as the modes on a data attribute, would remove the sleeps.

## Failure classes
| Class | Result |
|---|---|
| Lost handshake | Ruled out: one WebSocket (no loss inside it). A dropped connection gets a fresh `View`, and the lease re-ask is the existing D685 path. No token or lease state is added. |
| Stale connection | Ruled out: every new handler is reset on close and on a new connect (`mux.js:320-321`, `358-359`), and the handlers are tied to `current`. |
| Split stream | Executed probe: the checkpoint carries DECCKM, `?2004`, `?1002` and `?1006`, and a DECSET cut at every byte across `Output` frames gives the right modes. |
| Silent truncation | Ruled out: the legacy mouse form past cell 222 sends no report instead of a cut one (`modes.rs:143-144`). Sizes are checked locally (`validate_size`), and `mux_fit` keeps requests inside the server's limits. A paste over 64 KiB while the lease is being asked for closes the socket, but that path already existed at base. |
| Secrets | Ruled out: no new files, logs or local echo. Removing the paste end marker loops, so a marker that re-forms after a removal is also removed (`modes.rs:69-71`). |
| Deadlines, last output, outside config | Not touched by the diff. |
| Timing in tests | See the optional improvement above. In `web_view.rs`, `owner.request` waits for `Done`, so the lease hand-off is ordered. |
| Agent contract | No `CATALOG` or `schema.rs` change; `Resize` and `BlockResized` already exist; ctl and MCP are unaffected. |
| Tests | Every changed behaviour has a test that would go red without it. At base they don't compile, because the API is new. |

The docs and change fragment agree with the code apart from R1.

## Checks
| Check | Result |
|---|---|
| `cargo test -p rusty_mux_web` | 36 passed |
| `cargo clippy -p rusty_mux_web -p rusty_mux_server --all-targets -- -D warnings` | clean |
| `python3 .github/scripts/changes.py check` | 1558 fragments ok |
| `cargo test -p rusty_mux_server` | failed in lib `endpoint::tests` with EPERM on socket and chmod calls |
| `cargo test -p rusty_mux_tui` | failed in lib `udp::tests` (5 tests) |
| `cargo test -p rusty_mux_ctl` | failed in lib `tests::the_library_refuses_bridge_without_connecting` with EPERM |
| `cargo test -p rusty_mux_server --test web_view` | both tests failed at `bind: Operation not permitted` |
| Scratch probes (R1, K1 against c2b7737c, modes) | results as reported above |

All the failures come from the sandbox refusing Unix socket binds and local networking, not from the diff, and none of the failing files are in the diff. None of these three suites, nor `web_view`, has been seen passing.

## Validation gaps
- **Server integration tests**: `web_view.rs`, including the new resize test, and the ignored `web_browser.rs`. They need Unix sockets; settle them with CI's `rusty_mux_server` job and `--test web_browser -- --ignored`.
- **`input.mjs`**: there is no `wasm32-unknown-unknown` target or Playwright Chromium here; settle it with the `rusty-mux-web-wasm` CI job.
- **The lib tests above**: they need a host without the sandbox's socket limits.
- **CI on this head**: I didn't see its result.
- **D1102–D1106**: remind-me was unavailable, so I checked against the repo docs only.

## Verdict: **changes required** (R1)
