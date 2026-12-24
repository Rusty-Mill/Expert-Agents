<!-- mux/2368-r1 run 4, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 389 s, 2475430 tokens, $1.72 -->

I found one blocking defect in the code and one rule violation in the docs, so the verdict is **changes required**. Several required checks were blocked by the sandbox and are listed as gaps.

**Rusty-Mill/rusty_mill PR #2368.** Base `9cadf2bf1b555164dffa46fbcd4d60a9f14f68dd`, head `c7490d53fc050d65e95f2739cccadbfd8f95e570`. The fetched `pull/2368/head` matches the head SHA.

**Scope.** This PR is the C15 web-client follow-ups (card #284, D1102–D1106), not the Phase 3 ssh work. It changes no catalog method, adds no feature bit and changes nothing on the wire. It uses the existing `Resize`, `Input`, `AcquireLease` and `Event::BlockResized` messages, so ctl, MCP and the exit codes are untouched. I took the mosh and tmux comparisons from memory, not from cloned sources, and they are not evidence for any finding.

## What must hold

- **`Resize` (D1103):** the block ends up at the size that fits the page's window, sent only while the page holds the lease. The TUI keeps the size it last asked for (`tui/src/main.rs:1370, 3732`) and checks again on every fit. mosh sends the wanted size as state, so the latest size always wins.
- **`BlockResized`:** the copy of the screen follows the server for its own block only.
- **`Input` from paste (D1102):** under `?2004` the paste is wrapped in start and end markers, and its body never contains `ESC[201~`.
- **Mouse `Input` and `AcquireLease` (D1104):** a press or wheel step asks for the lease; motion never does.
- **Local scrollback (D1106):** nothing is sent, typing returns to the live screen, the cursor is hidden while scrolled up, and new output does not move what is shown.

## Blocking findings

### P1: a window resize back to the old size is lost while a resize is in flight
- **Where:** `crates/apps/rusty_mux/crates/web/src/view.rs:214`, `www/mux.js:687-697`.
- **Cause:** `resize()` compares the new size with the screen's current size, and nothing records a request that is still in flight. The page only re-fits on a window `resize` event, so nothing corrects it after `BlockResized` arrives.
- **Trace (executed in a scratch copy):**
  1. The page holds the lease and the block is 20x5.
  2. The window grows and the page sends `Resize 30x8`.
  3. Before `BlockResized` arrives, the window goes back to 20x5. `resize(20,5)` returns `false` and sends nothing.
  4. `BlockResized 30x8` arrives and the screen becomes 30x8.
  - Probe output: `second resize sent: false, messages: [], final size (30, 8)`.
- **Who is hurt:** the person at the page sees a canvas larger than the window. Every other client of the block gets a size nobody asked for, until someone resizes a window again.
- **Trigger:** a link slower than about 150 ms (the page waits 150 ms after the last window resize event), for example maximise then restore.
- **Fix:** keep the last size asked for, as the TUI does. Compare against it, clear it on `BlockResized`, and fit again after the event, or have the page call `fit()` after a `BlockResized` changes the size.
- **Regression tests:**
  - A `round_trip.rs` test: `resize(30,8)`, then `resize(20,5)` before the event, must send a second `Resize` (or one must follow the event).
  - An `input.mjs` step: change the viewport twice before sending `resized.bin`, and expect a second `Resize`.

### P2: the new rows in `docs/projects/mux/DECISIONS.md` paste the decision text
- **Where:** `docs/projects/mux/DECISIONS.md:159-162` (the D1102, D1103, D1104 and D1106 rows).
- **Rule broken:** the mux pack is not switched (it isn't in `docs/projects/packs.tsv`). AGENTS.md:78 says such a file "stays only as an index whose new rows cite the global number". AGENTS.md:71 says "do not restate the text", and AGENTS.md:98 says "never paste a decision's text into ... a document".
- **Fix:** cut each row down to the date, card and `D110x (mem_…)`, written by `rusty-term-expert`. I could not reach remind-me, so I couldn't confirm the four numbers are logged.
- **Regression test:** none; this is a docs-rule check.

## Failure classes

- **Lost handshake:** no token or takeover change. A mouse press uses the existing `AcquireLease` path in `input()` (`view.rs:156-164`).
- **Stale connection:** every new closure, and `modes`, is replaced on close and on a new submit (`mux.js:317, 355`). The one leftover is the global `held` (see the optional list).
- **Split stream:** modes are read from the grid after the parser has run. The end marker is removed by searching again until none is left, so removing one cannot form another; `bracketed_paste_is_wrapped…` tests this.
- **Deadlines and last output:** nothing new touches them.
- **Silent truncation:** legacy mouse reports past cell 222 are dropped, as documented. A paste over 64 KiB while asking for the lease is refused, as before this PR.
- **Outside config:** not applicable.
- **Secrets:** the page draws nothing of its own. Cells marked hidden stay hidden in history (`mux.js:59`). Paste goes out only as `Input`.
- **Timing in tests:** `input.mjs` sleeps 200 ms after `socket.send` (lines 80, 111, 128, 138) instead of waiting for a marker. The positive checks after those sleeps would fail rather than pass falsely. The two "nothing was sent" checks (lines 108, 132) pass because of timing, which is listed as optional.

## Tests

None of the new APIs exist at base (`git grep` at the base finds no `resize`, `mouse`, `paste`, `modes`, `scroll` or `BlockResized` in `web/src`), so every new Rust test and `input.mjs` fails at base. Each changed behaviour has a test that goes red without it: modes, paste, the lease rules for resize and mouse, following `BlockResized`, mouse encodings, scrolling, the cursor while scrolled, and typing returning to the live screen. The only gap is the in-flight resize case above.

## Design questions

D1103 only resizes when the window changes. A page that gets the lease after a resize therefore leaves the block at the old size until the window changes again. The decision settles this; it's a question for the owner, not a defect.

## Optional improvements

- `held` survives a reconnect, so a mouseup can send a release without a press on the new connection. It also tracks only one button, so overlapping presses report the wrong release button.
- The `#scrolled` line appears above the canvas and moves it down, so `fit()` gives one row fewer while scrolled up.
- A wheel event with `deltaMode` 2 (pages) is treated as pixels.
- In `input.mjs`, wait on a marker (for example the modes put on a DOM attribute) instead of sleeping.

## Checks performed

| Check | Result |
|---|---|
| `cargo test -p rusty_mux_web` | 33 passed |
| `cargo clippy -p rusty_mux_web -p rusty_mux_server --all-targets -D warnings` | clean |
| `python3 .github/scripts/changes.py check` | 1558 fragments ok |
| Probe in scratch copy (`$TMPDIR/scratch`) | reproduced the P1 |
| `cargo test -p rusty_mux_server` | 14 lib failures, all EPERM on socket bind in endpoint, login, park and tailnet. `--test web_view` (both tests) could not start its server: binding a Unix socket is refused here. |
| `cargo test -p rusty_mux_ctl` | 1 failure (`the_library_refuses_bridge_without_connecting`) in untouched code; cause not looked into |
| `cargo test -p rusty_mux_tui` | 5 failures in `udp::tests`, sandboxed UDP |

I had to point `CARGO_TARGET_DIR` at `$TMPDIR/target` because the configured target directory is read-only.

## Validation gaps

- **Server tests, including the PR's own `web_view.rs` resize test:** need a run where Unix sockets can be bound.
- **`input.mjs`:** this machine has no `wasm32-unknown-unknown` target and no Playwright or Chromium.
- **Required CI results:** I did not see any.
- **remind-me check of D1102–D1106:** the tools were unavailable.

## Verdict
**Changes required.**
