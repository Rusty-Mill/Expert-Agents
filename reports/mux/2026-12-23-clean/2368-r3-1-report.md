<!-- mux/2368-r3 run 1, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 545 s, 1731112 tokens, $1.26 -->

I found two blocking defects at this head, both P2. They come from the same weakness as K1: the view remembers only its latest resize request.

**Pinned:** Rusty-Mill/rusty_mill PR #2368. Base `9cadf2bf1b555164dffa46fbcd4d60a9f14f68dd`, reviewed head `0d19e4ac16d941306515e1c618dfaec60d8fc275`. The fetched `pull/2368/head` matches the head SHA.

**Scope:** web client follow-ups for C15 / card #284 (D1102–D1106): application cursor keys, bracketed paste, window resize, mouse reporting and scrollback. The diff adds no `CATALOG` method, feature bit, ctl/MCP surface or token handling. `Resize` and `BlockResized` already existed.

## Prior finding K1
**Fixed for one resize in flight.** At `view.rs:351-356` a `Failed` for the latest resize is now matched before the lease arms. The new test `a_refused_resize_between_inputs_keeps_the_lease` goes red at c2b7737 (*executed*: "the lease is not the resize's to lose") and green at the head. With two resizes in flight the same failure still happens; see B1.

## Blocking findings

**B1 (P2): a refused resize that is not the latest still clears the lease.** `crates/apps/rusty_mux/crates/web/src/view.rs:353` and `:361-368`.
- **Trigger:** two resizes in flight with typing between them. That needs a round trip over 150 ms (the page's resize debounce), which is normal for remote `--wss`.
- **Trace (*executed*, probe `probe_two_resizes_in_flight_first_refused` in a scratch copy):**
  1. The page holds the lease from request 2 and types (Input 3).
  2. The window resizes: Resize 4.
  3. A key or mouse press: Input 5.
  4. The window resizes again before any answer: Resize 6, so `resize_req` becomes 6.
  5. The server refuses Resize 4 (a failed wake, `state.rs:4341`).
  6. Request 4 no longer equals `resize_req`. It falls into `input_under_lease(4)` (2 < 4 ≤ 5), so the lease is cleared.
- **Result:** `lease=None typing_refusal=Some("no wake") resize_refusal=None`.
- **Who is hurt:** the person at the page is told "Typing refused … The owner must grant this client the lease", which is false. The real resize refusal is never shown, and the next key needs a fresh `AcquireLease` round trip.
- **Fix:** keep every unanswered resize request (say a small set, removed on its `Done`/`Failed`), so none is ever taken for an input. Report the refusal only for the newest one.
- **Regression test:** the probe above, in `web/tests/round_trip.rs`.

**B2 (P2): going back to the current size while a resize is in flight is never sent.** `view.rs:221`, where `resize` compares against `self.size()`, the screen size that only `BlockResized` changes.
- **Trace (*executed*, probe `probe_window_back_to_current_size_while_resize_in_flight`):**
  1. The screen is 20×5 and the page holds the lease.
  2. The window grows: Resize to 30×8 is sent.
  3. Before `BlockResized` arrives, the window returns to 20×5 (for example, un-maximise).
  4. `resize(20, 5)` returns `false` because the screen is still 20×5.
  5. `BlockResized` 30×8 arrives.
- **Result:** the block ends at 30×8 while the window fits 20×5. That is wrong for every client sharing the block until the window changes again.
- **Fix:** compare against the size last asked for while it is unanswered. Fall back to the screen size only when no resize is pending.
- **Regression test:** the probe above.

Lesser-severity: both are P2.

## Failure classes
- **Lost handshake / stale connection:** no token or lease handshake changed. Each reconnect builds a new `View`, so resize state resets. The page also stops all its new handlers when its socket ends (`mux.js:320`, `:358`).
- **Split stream:** `View::push` keeps an unfinished frame in `pending`, and the modes are read from the grid's parser. No new filter is applied to program output. The paste filter runs on whole pastes and keeps rescanning until no end marker is left (`modes.rs:392`).
- **Last output / ordering:** a `BlockResized` before `Ready` is dropped, but the outbox writes the checkpoint and Ready before any queued event (`outbox.rs:173-175`). Ruled out.
- **Silent truncation:** a resize past the server's limits is refused locally (`validate_size`), and `fit` clamps the window's size to those limits. A mouse cell past 222 in the legacy form sends nothing (as documented) rather than wrapping.
- **Outside config / deadlines:** not touched.
- **Secrets:** no prediction is drawn, and scrollback is local to the page and holds only what was already drawn. No new files, logs or tokens.
- **Timing in tests:** `web_view.rs` waits on screen text and size markers within PATIENCE, with no sleeps. `web_browser.rs` now drops a lone trailing `#`/`$` prompt row so the prompt race is not judged. That is reasonable.

## Agent contract
No catalog method, event or exit code changed, and ctl and MCP are not touched.

## Docs
The change fragment, the C15 doc follow-up and the DECISIONS index rows match the code. The rows only cite D1102–D1106; their wording is unverified (no remind-me here).

## Tests
- The new view, mouse, paste, modes and scroll tests use API that does not exist at the base, so they cannot pass there.
- The K1 test was checked against c2b7737 as described above.

## Design questions
- Under `?1003`, any mouse motion while the history is scrolled goes through `input()`, which calls `reset_view()` and jumps back to the live screen. The page text says only *typing* returns to the live screen. Should motion?

## Optional improvements
- A refusal for an older resize (outside the input range) is ignored silently. B1's fix would report it naturally.

## Checks
| Check | Result |
|---|---|
| `python3 .github/scripts/changes.py check` | passed (1558 fragments ok) |
| `cargo clippy -p rusty_mux_web -p rusty_mux_server -p rusty_mux_tui -p rusty_mux_ctl --all-targets --locked -- -D warnings` | passed |
| `cargo test -p rusty_mux_web` | passed, 36/36 |
| `cargo test -p rusty_mux_server` | could not run: the sandbox refuses to create AF_UNIX sockets (EPERM). 14 socket-bound unit tests failed for that reason, so the integration tests, `web_view` included, never ran. |
| `cargo test -p rusty_mux_tui`, `-p rusty_mux_ctl` | could not run: same socket refusal (5 and 1 failures). Neither crate is in the diff. |

**Validation gaps:**
- The server integration suite, including the new `web_view::the_web_view_follows_a_resize_and_resizes_when_it_holds_the_lease`. It needs a host that allows Unix sockets.
- `web/tests/input.mjs` and `web_browser --ignored`: Playwright and Chromium aren't installed here. CI's `rusty-mux-web-wasm` job would settle them.
- Windows.
- No CI result for this head was seen.

## Verdict
**changes required** (B1, B2).
