<!-- mux/2368-r1 run 5, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 727 s, 3393583 tokens, $2.23 -->

# Review of PR 2368: C15 web client follow-ups (modes, resize, mouse, scrollback)

**Verdict: changes required.** I found four P2 defects and no P0 or P1. Several required checks could not run in this sandbox; they are listed under validation gaps.

- **Repository:** Rusty-Mill/rusty_mill, PR #2368
- **Base:** `9cadf2bf1b555164dffa46fbcd4d60a9f14f68dd`
- **Head reviewed:** `c7490d53fc050d65e95f2739cccadbfd8f95e570`. `git fetch origin pull/2368/head` gives `FETCH_HEAD` equal to this SHA, and the base is the merge-base.
- **Commits:** six (`f056aff89`…`c7490d53f`). The PR covers card #284: the C15 W5 leftovers (D1102, D1103, D1104, D1106).

The diff does not touch the Phase 3 ssh path, `CATALOG`, ctl, MCP or the wire format.

## Step 1: invariants for what the diff touches

| Item | Invariant (source) | Prior art |
|---|---|---|
| `View::resize` → `Resize` | Only the lease holder resizes (`core/src/mux.rs:773-790`, `authorize_input`). The size must pass `validate_size` (`proto/src/checkpoint.rs:13-25`). The screen changes only on `BlockResized` (D1103). | tmux `refresh-client -C`: the server picks the size. |
| `BlockResized` handling | The grid is resized as the TUI does it (`tui/src/main.rs:1569-1576`), in stream order with `Output`. | — |
| `Failed{req}` routing | A late answer must not clear a newer lease or its bytes (`view.rs:319-329`, D685). | mosh: acks are tied to state numbers. |
| `mouse_report` | xterm ctlseqs: `?1000`/`?1002`/`?1003` levels, SGR `?1006`, legacy +32 encoding (cell 223 and beyond is unencodable), wheel is 64/65 with no release. Mode bits match `rusty_term_core` (`core/src/parser.rs:1401-1421`). | GUI `SgrEncoder` (`rusty_term/src/gui/window.rs:3231-3260`). |
| `View::mouse` and the lease | A press or wheel step asks for the lease, motion never does (D1104). | — |
| `paste_bytes` | Wrapped only under `?2004`, and the body never carries `ESC[201~` (D1102). | xterm bracketed paste. |
| `scroll`, `cells`, `cursor` | Local only; the alternate screen has no history; the cursor is hidden while scrolled; typing returns to the live screen (D1106). | GUI local view (C10). |
| `mux.js` handlers | Per-connection closures are reset on close and on a new connect. Old sockets are ignored through `current`. | — |

## Blocking findings

### P2-1: a refused `Resize` is either dropped silently or reported to the lease holder as "Typing refused"

- **Where:**
  - `crates/apps/rusty_mux/crates/web/www/mux.js:161-166`: `fit()` clamps each axis to 4096, but the server also limits total cells.
  - `crates/apps/rusty_mux/crates/web/src/view.rs:211-219` and `:247-249`, `:322-329`: the `Failed` reply to a `Resize` is matched by `input_under_lease`.
- **Trigger:** `fit()` asks for any size up to 4096×4096. The server's `validate_size` refuses anything over 65,536 screen cells or over 4,194,304 cells including history (`cols*(10000+2*rows)`). With the page's 16 px font (10×20 px cells):

  | Window | Size asked | Result |
  |---|---|---|
  | 4K at 100% | 382×102 | accepted |
  | 4K at 90% zoom | 425×114 | refused |
  | 4K at 80% zoom | 478×129 | refused |
  | 5120×2160 ultrawide | 510×102 | refused |

- **Failure scenario (executed, scratch probe crate path-depending on the head's crates):**
  1. The page holds the lease and the window grows. After the 150 ms debounce it sends `Resize{req:10, 500×100}`.
  2. The person types a key, which sends `Input{req:11}` (`last_input = 11`).
  3. The server answers `Failed{req:10, "terminal dimensions exceed …"}`.
  4. Because 10 is in `held_from..=last_input`, `input_under_lease(10)` is true. The page sets `lease = None` and `typing_refusal = <size text>`.
  5. `mux_push` returns 2, and `mux.js:298` shows *"Typing refused: terminal dimensions exceed … The owner must grant this client the lease (C14, C77)."*

  The probe printed `mux_push -> 2, lease None, refusal Some("terminal dimensions exceed …")`. Without step 2, the probe got `mux_push -> 0` and the size stayed `(20, 5)`: the block simply never fits the window, and the person is told nothing.
- **Who is hurt:** the person at the page. They hold the lease but are told the owner must grant it, and their resize silently does nothing. No input is lost: the next key re-asks, and the core returns `Ok` to the current holder (`core/src/mux.rs:1636`).
- **Required correction:**
  - Clamp `fit()` (or `View::resize`) with `rusty_mux_proto::checkpoint::validate_size`. It is already available through the `screen` feature.
  - Track the outstanding `Resize` request number so its `Failed` never enters the typing-refusal path, and show its reason separately.
- **Regression test:** in `web/tests/round_trip.rs`, take a leased view, call `resize(500,100)`, call `input(b"x")`, push `Failed{resize_req}`, and assert `lease() == Held` and `typing_refusal().is_none()`. Add a second test that `resize(500,100)` is refused or clamped locally. Both go red at head.

### P2-2: a wheel event with no vertical delta is reported to the program as wheel-down, and Shift+wheel history scrolling depends on the browser

- **Where:** `crates/apps/rusty_mux/crates/web/www/mux.js:215` (`e.deltaY < 0 ? 4 : 5`) and `:216-217`.
- **Failure scenario (source-traced):**
  - While the program tracks the mouse (for example vim with `mouse=a`, or htop), a horizontal trackpad swipe or tilt-wheel step produces `deltaY === 0, deltaX ≠ 0`.
  - `0 < 0` is false, so every such event sends `ESC[<65;x;yM` (wheel down). The program scrolls down although the person scrolled sideways.
  - Without tracking, the same events give `lines = 0`, then `mux_scroll(-0)`, then `scroll_view_up(0)`: nothing happens, which is correct.
  - D1106 says the wheel with Shift scrolls history while the program tracks the mouse. Where the browser or OS turns Shift+wheel into a horizontal delta, that path gets `deltaY = 0` and scrolls nothing.
- **Validation gap:** I could not show the Shift conversion here. It needs a physical wheel in Chromium/Firefox on Linux, Windows and macOS; Playwright's CDP `mouse.wheel` skips the platform layer.
- **Who is hurt:** the person using a trackpad on a mouse-tracking program.
- **Required correction:** report nothing when `deltaY === 0`. For the Shift path, use `deltaY || deltaX` (or document the platform behaviour).
- **Regression test:** in `input.mjs`, with `mouse_on.bin` applied, dispatch `new WheelEvent("wheel", {deltaX: 40, deltaY: 0})` and assert nothing is sent. Add a Shift+horizontal wheel that must move `#scrolled`.

### P2-3: `input.mjs` passes because of a sleep, not a waited-for marker

- **Where:** `crates/apps/rusty_mux/crates/web/tests/input.mjs:79-80`, and the same pattern at `:111` and `:128`.
- **Trace (source-traced):**
  - Line 79 waits for `querySelectorAll("canvas").length`. The page always has exactly one canvas, so that wait is satisfied at once and proves nothing.
  - What actually lets `ArrowUp` produce `ESC O A` at line 82 is the 200 ms sleep on line 80, during which the page receives and applies `modes_on.bin`.
  - Lines 111 and 128 do the same for `mouse_on.bin` and `mouse_off.bin`.
  - On a loaded CI runner this goes red at random, against the "Timing in tests" rule.
  - The negative checks at `:107-108` and `:131-132` likewise rely on a 200 ms quiet period. Their ordering mostly saves them, as later typed indices would mismatch.
- **Required correction:** give the page a state the test can wait on after each `onmessage`, for example a `data-modes` attribute on `#screen` holding `mux_modes(view)`. Wait for the expected value instead of sleeping.
- **Regression test:** the same script with the sleeps removed. It must stay green when an artificial 500 ms delay is put on `socket.send`.

### P2-4: the `mux_mouse` doc comment promises error text that the bad-argument paths never set

- **Where:** `crates/apps/rusty_mux/crates/web/src/ffi.rs:255-256` versus `:271`, `:277`, `:286` and `:289`.
- **Trace (source-traced):**
  - The doc says "-1 on a bad argument or a local refusal (text in `mux_error`)".
  - The paths for an unknown `action`, unknown `button` and out-of-range `col`/`row` return -1 without calling `set_last_error`.
  - `mux.js:260` then calls `fail()`, which closes the socket and shows the *previous* error text, or an empty one.
  - The page does not reach this path today (its arguments are clamped), so the impact is on a future or other ABI caller.
- **Required correction:** set the error text on each of those paths, as `mux_resize` does at `:145`.
- **Regression test:** extend `the_c_abi_reports_the_mouse` to call `mux_mouse(view, 9, 0, 0, 0, 0)` and assert -1 plus a non-empty `mux_error`.

## Step 2: failure classes

| Class | Result |
|---|---|
| Lost handshake | A lost `Done` for `AcquireLease` is unchanged (pre-existing). A lost `Resize` reply is harmless: nothing waits on it, and the screen follows `BlockResized`. A delivered refusal is mishandled: P2-1. |
| Stale connection | `mux.js:317` and `:351-352` reset all new closures and `modes`. `onmessage` is filtered by `current`. The `held` button survives a reconnect, so a release on the new connection completes the press the program saw on the old one. Ruled out. |
| Split stream | Modes are read from the `View`'s own grid after the parser, so split DEC sets are handled by `AnsiParser`. No new byte filter was added. Ruled out. |
| Deadlines | No new reads or deadlines. N/A. |
| Last output | No close path changed. N/A. |
| Silent truncation | The `Resize` refusal is swallowed: P2-1. Paste over `WAITING_MAX` is refused, not cut (pre-existing `view.rs:156`). |
| Outside config | No ssh, env or `TMPDIR` use. N/A. |
| Secrets | No prediction. Paste goes as `Input`, so a hidden prompt draws nothing. Scrollback shows only what was already drawn. No new files. Ruled out. |
| Timing in tests | `input.mjs`: P2-3. In `web_view.rs:150-179`, the new test waits on markers (`wait_for("held")`, `wait_for_size`) with `PATIENCE`. No `Notify` is involved. |

## Step 3: agent contract

No catalog method, event, feature bit or exit code is added or changed; `schema.rs` is untouched. `BlockResized` was already in the catalog's event set. Nothing to check against ctl, MCP or `AGENT-PLACEMENT.md`.

## Step 4: docs and scope

- The change fragment, `C15-WEB-CLIENT.md` and D1102–D1106 match the code. One exception: D1103 says resize is "checked by" three tests, and none covers a refused resize (P2-1).
- The work is within card #284's follow-ups, with no scope drift.
- `SKILL.md` is unaffected (no agent surface).

## Step 5: tests

Each new test fails to compile at base, because `View::resize`, `paste`, `mouse`, `scroll`, `modes` and the new FFI exports are missing. So every one is red at `BASE_SHA`.

| Behaviour | Test |
|---|---|
| DECCKM and bracketed paste | `modes_follow_what_the_program_asked_for`, `bracketed_paste_is_wrapped_and_cannot_carry_its_own_end`, `input.mjs` |
| Resize, lease only | `resize_is_sent_only_under_the_lease_and_never_asks_for_it`, `web_view.rs::the_web_view_follows_a_resize_and_resizes_when_it_holds_the_lease` |
| `BlockResized` | `the_screen_follows_the_servers_resize_event` |
| Mouse levels, encodings, lease | `mouse_reports_follow_the_level_and_the_encoding_the_program_asked_for`, `a_mouse_press_asks_for_the_lease_but_motion_alone_does_not` |
| Scrollback | `the_view_scrolls_into_history_and_back`, `the_alternate_screen_has_no_history_to_scroll` |

Missing coverage:
- **Refused resize:** belongs in `round_trip.rs` (P2-1).
- **Horizontal or zero-`deltaY` wheel:** belongs in `input.mjs` (P2-2).

## Design questions (documented behaviour that may hurt a person)

1. **D1103:** a page that gains the lease keeps the block's old size until the window next changes. A block larger than the window gives page scrollbars while the wheel over the canvas is captured. Should gaining the lease trigger one `fit()`?
2. **D1104:** a wheel step over a mouse-tracking program asks for the lease. A viewer scrolling over vim therefore takes a free lease from nobody in particular, while hover is carefully excluded. Is that intended for the wheel?

## Optional improvements (not blocking)

- **Hover resets scrollback:** `View::mouse` → `input()` resets the scrollback view, so under `?1003` with the lease held, merely moving the mouse after a Shift+wheel jumps back to the live screen (`view.rs:143-146`). Mouse reports could skip `reset_view`.
- **Page-mode wheel:** `deltaMode === 2` is treated as pixels (`mux.js:216`).
- **Ctrl+wheel zoom:** the unconditional `preventDefault` (`mux.js:214`) blocks Ctrl+wheel browser zoom over the canvas.
- **One wheel step still pinned:** `input.mjs:141-142` still expects exactly 3 lines from a real `page.mouse.wheel`, which the later commits' rationale says can vary. Use the hand-made `wheel()` there too.
- **Process note:** the four new `docs/projects/mux/DECISIONS.md` rows restate the decision text. AGENTS.md says unswitched packs keep index rows that cite the global number, written by the pack's expert. The pack's own D685 row set the same precedent, so this is for the owner of that rule rather than a code finding.

## Checks run

| Check | Result |
|---|---|
| `cargo test -p rusty_mux_web --locked` | **33 passed, 0 failed** |
| Probe crate (scratch, path deps on the head's crates) | P2-1 reproduced, output quoted above |
| `cargo clippy -p rusty_mux_web -p rusty_mux_server --all-targets --locked -- -D warnings` | **exit 0** |
| `python3 .github/scripts/changes.py check` | **exit 0**, 1558 fragments ok |
| `cargo test -p rusty_mux_server --locked` | lib: 371 passed, 14 failed, then stopped. `--test web_view`: 2 failed (the new resize test and the existing convergence test). |
| `cargo test -p rusty_mux_tui --locked` | lib: 123 passed, 5 failed |
| `cargo test -p rusty_mux_ctl --locked` | lib: 257 passed, 1 failed |

For the server, TUI and ctl failures:
- Every failure traces to the sandbox blocking AF_UNIX sockets: `bind`/`listen` fail with `Operation not permitted`, and even a plain `socket(AF_UNIX)` in Python fails. The few assertion failures sit in socket-backed tests.
- None of the failing crates' sources are in the diff; it touches only `server/tests/web_view.rs` there.
- These are **not** passes; they are listed below as unverified.

## Validation gaps

- **Server suite, including the new `web_view` resize test, plus the TUI and ctl suites:** they need a host that allows Unix sockets. Run `cargo test -p rusty_mux_server -p rusty_mux_tui -p rusty_mux_ctl --locked` outside this sandbox, or check the CI result for this head.
- **Browser checks:** `input.mjs`, `keys_focus.mjs` and `reconnect.mjs` need Playwright and Chromium (not installed) and the wasm target (only `x86_64-unknown-linux-gnu` is installed, so `cargo build --target wasm32-unknown-unknown` failed). The CI job `rusty-mux-web-wasm` settles them.
- **Shift+wheel on real hardware** (P2-2's second half): a physical wheel in Chromium and Firefox on Linux, Windows and macOS.
- **Windows:** not run.

## Verdict

**Changes required.** Fix P2-1 to P2-4, each with the regression test named above.
