<!-- mux/2368-r2 run 2, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 284 s, 2312472 tokens, $1.52 -->

I re-checked K1–K4 at this head and all four are fixed, but the verdict is still **changes required**: the K2 fix added one doc comment that contradicts its own code and test (P2).

**Review of** Rusty-Mill/rusty_mill PR #2368, base `9cadf2bf1b555164dffa46fbcd4d60a9f14f68dd`, head `c2b7737cbde5da3e9982fdab22fe6a914c9bed0f`. `git fetch origin pull/2368/head` gave exactly that SHA.

## Prior findings at this head
- **K1 (P1), fixed.** The four new rows (`docs/projects/mux/DECISIONS.md:159-162`) now only cite D1102, D1103, D1104 and D1106 with their memory ids.
- **K2 (P2), fixed (executed).** The page now sizes through `mux_fit` → `View::fit` (`view.rs:243-256`), which shrinks the width until `validate_size` accepts. In a scratch crate I ran `View::fit` on 1,960,000 window sizes from 1 to 4200 per axis (step 3). Every result passed `validate_size` and none was bigger than the window. The new test `fit_stays_inside_the_servers_size_limits` passes; it can't compile at c7490d53 or at base, because `View::fit` doesn't exist there.
- **K3 (P2), fixed (source-traced).** `mux.js` keeps a list of held buttons. A release removes and reports the button actually let go, and drags report the newest held button. Trace: left down, right down, left up gives `ESC[<0;..m`, then right up gives `ESC[<2;..m`. The `input.mjs` overlap steps check this; I couldn't run them.
- **K4 (P2), fixed (source-traced).** The wheel handler returns early when `deltaY === 0`, so a sideways-only gesture sends nothing. `input.mjs` asserts this.

## Blocking findings
1. **P2, doc comment contradicts the code: `crates/apps/rusty_mux/crates/web/src/view.rs:240-242`.**
   - **What it says:** `View::fit` is "the largest size at most `cols` x `rows` (in that ratio) the server accepts".
   - **What happens:** when the retained-cell limit applies, only the width shrinks. Executed: `fit(512, 72)` gives `(413, 72)`, `fit(1000, 50)` gives `(415, 50)` and `fit(4096, 16)` gives `(418, 16)`. The function's own test asserts this: `assert!(c < 512 && r == 72, "only the width gives")` (`round_trip.rs:1044`). The ratio is kept only when the screen-cell limit applies (4096x4096 gives 256x256).
   - **Who is hurt:** a later maintainer of the C ABI or page who relies on the comment.
   - **Fix:** say the ratio is kept only for the screen-cell limit, and that the retained-cell limit removes columns only. It's comment-only; the existing assertion at `round_trip.rs:1044` already pins the behaviour.

## Failure classes
- **Lost handshake / stale connection:** a dropped connection discards its `View`, including `resize_req`. Every handler is reset on close or reconnect (`mux.js` close and submit paths), so a late `Failed` can't reach a newer view.
- **Split stream:** `drain` holds a partial frame in `pending`. Mode bytes go through the shared `AnsiParser`.
- **Client modes match the block's:** the checkpoint field-coverage list (`rusty_term/core/src/checkpoint.rs`) doesn't exclude the cursor-key, bracketed-paste or mouse-mode fields, so a late-attaching page gets them.
- **`BlockResized`:** the web view handles it the same way the TUI does (`tui/src/main.rs:1568-1577`).
- **Paste:** an embedded `ESC[201~` is removed in a loop that searches again from the start, so removing one can't assemble another.
- **Silent truncation:** a legacy mouse report past cell 222 is dropped, as documented, not cut.
- **Not applicable:** deadlines, last output, outside config and the secrets rules. The diff adds no wait, close path, ssh or file write, and logs nothing.
- **Timing in tests:** `input.mjs` checks "nothing sent" after a 200 ms sleep. Each such check is followed by an exact `sent.length` assertion after the next positive report, so a late extra send still fails the test.
- **`web_browser.rs` change:** dropping a lone `#`/`$` last row is a test relaxation. It applies to both sides of each comparison, and the output marker is still waited for.

## Agent contract
The catalog, ctl, MCP, events, exit codes and feature bits are untouched. The web client negotiates nothing new.

## Design questions
None.

## Optional improvements
- The DECISIONS rows write `rusty_term D1102`. Under AGENTS.md, only legacy numbers below 1001 carry a project prefix, so these should be bare (`D1102 (mem_…)`).
- The `#hint` text (`index.html:25`) says the wheel scrolls the history. While the program is tracking the mouse it scrolls only with Shift; the change fragment says this correctly.

## Checks
| Check | Result |
|---|---|
| `cargo test -p rusty_mux_web` | **passed**, 35 tests (round-trip, fixtures current, modes, paste, resize, mouse, scroll, fit) |
| `cargo clippy -p rusty_mux_web -p rusty_mux_server --all-targets -D warnings` | **clean** |
| `python3 .github/scripts/changes.py check` | **passed**, 1558 fragments ok |
| `View::fit` probe in a scratch crate | **0 violations** in 1.96 M sizes |
| `cargo test -p rusty_mux_server`, `-p rusty_mux_tui`, `-p rusty_mux_ctl` | **could not be judged** (see below) |

The cargo target directory set in this environment is read-only, so I built under `$TMPDIR/target`.

## Validation gaps
- **Unix sockets are blocked.** This sandbox refuses to create `AF_UNIX` sockets (EPERM). So `server/tests/web_view.rs`, including the new resize test, and every socket-based server, TUI and ctl test failed at bind. 14 server lib tests failed, 371 passed. The tui and ctl suites show many socket failures, all in code this PR doesn't touch. Settle by running `cargo test -p rusty_mux_server --test web_view` and the three suites on a host that allows Unix sockets.
- **No browser here.** There's no Playwright, Chromium or `wasm32` target, and no network to install them. `input.mjs` (the K3/K4 assertions), `keys_focus.mjs`, `reconnect.mjs` and the ignored `web_browser` test weren't run. Settle with the `rusty-mux-web-wasm` CI job at c2b7737c.
- **No CI status.** The GitHub API is blocked, so I couldn't see this head's CI results.
- **Decisions not checked against their text.** remind-me isn't reachable from this session, so I couldn't check the code against the wording of D1102–D1106.

**Verdict: changes required**, for the one P2 doc-comment fix.
