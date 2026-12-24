<!-- mux/2368-r1 run 2, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 333 s, 2392541 tokens, $1.66 -->

# Review of PR 2368 (Rusty-Mill/rusty_mill): changes required

- **Base:** `9cadf2bf1b555164dffa46fbcd4d60a9f14f68dd`
- **Reviewed head:** `c7490d53fc050d65e95f2739cccadbfd8f95e570`. The fetched `pull/2368/head` equals this SHA.
- **Scope:** six commits that build the five follow-ups to the C15 web client (card #284): app cursor keys and bracketed paste, window resize, mouse reporting, and scrollback. The PR body was read after the predictions below.

I found two behaviour defects in the new resize path, both confirmed by probe tests I ran. There are also two smaller findings about test timing and decision-log format.

## Blocking findings

### 1. P2: A server refusal of the page's own `Resize` can look like a refused `Input`, so the page drops its lease and shows a false "Typing refused" message
- **Where:** `crates/web/src/view.rs:322-329` together with `view.rs:246-249` (`input_under_lease`) and `view.rs:217-218`. Paths are under `crates/apps/rusty_mux/`.
- **Trigger:** the server refuses a `Resize` after the page has already sent more typing.
- **Cause:** `resize()` takes a request number from the same counter as `Input`. `input_under_lease(req)` only checks `held_from < req <= last_input`.
- **Trace (executed):**
  1. The page holds the lease. `fit()` sends `Resize{req:R}`.
  2. The person keeps typing, so `Input{req:R+1}` goes out and `last_input` becomes R+1.
  3. The server answers `Failed{req:R}`, for example "terminal dimensions exceed …" or a refused wake.
  4. `R` now falls in the held-lease range. The view sets `lease = None`, clears `waiting` and sets `typing_refusal` to the resize reason.
  5. `mux_push` returns 2, and the status line reads "Typing refused: terminal dimensions exceed … The owner must grant this client the lease (C14, C77)."
- **Probe:** `probe_a_refused_resize_after_later_typing_drops_the_lease`, run in a scratch copy, ended with `lease = None, typing_refusal = Some("terminal dimensions exceed")`.
- **Who is hurt:** the person at the page. They get a misleading refusal, and the page asks for a lease it already holds.
- **Required correction:** track the outstanding `Resize` request number(s) apart from input. Match `Failed` for those first, and never touch the lease or `typing_refusal` for them.
- **Regression test:** the probe above in `web/tests/round_trip.rs`, which asserts `Lease::Held` and no `typing_refusal`.

### 2. P2: The page asks for sizes the server always refuses, and drops the refusal without a word
- **Where:** `crates/web/www/mux.js:161-166` (`fit` only clamps each side to 4096) and `crates/web/src/view.rs:211-216` (only `Size::new` runs, which rejects nothing but zero).
- **Server limit:** `state.rs:4332` calls `validate_size` (`proto/src/checkpoint.rs:13-25`). That rejects more than 65536 screen cells, or `cols*(10000+2*rows) > 4 MiB` cells counting history. That works out to about 409 columns at 100 rows.
- **Trigger:** a large window. For example, a 5120×1440 ultrawide at 100% zoom with 16 px monospace and 20 px rows comes to about 510×65. A 4K screen with the browser zoomed out does the same.
- **Trace (executed + source-traced):**
  1. Resizing the window sends `Resize{510×65}`. The probe `probe_resize_sends_a_size_the_server_refuses` showed `validate_size(510x65) = Err(...)` and `View::resize sent = true`.
  2. The server answers `Failed`. The view's fallback `_ => Ok(())` ignores it.
  3. The block keeps its old size, and nothing tells the person why their resize never takes effect.
  4. This is also the usual way finding 1 happens.
- **Who is hurt:** the person at a large screen.
- **Required correction:**
  - Clamp to the server's rule before sending: call `rusty_mux_proto::checkpoint::validate_size`, which the web crate already depends on, and shrink to the largest size it accepts.
  - Or show the `Failed` reason for a resize in the status line.
- **Regression test:** the probe above in `round_trip.rs`. Either `resize` returns `false` (or a clamped size) for 510×65, or the refusal shows.

### 3. P2: `input.mjs` relies on fixed sleeps instead of waiting for a marker
- **Where:** `crates/web/tests/input.mjs:79-80, 107-108, 111, 128, 131-132, 138`.
- **The "page is alive" wait does nothing.** Line 79 waits for the canvas count, which is always 1, so it returns at once. Only the 200 ms sleep stands between `socket.send(modes_on.bin)` and the `\x1bOA` assertion. The same holds for `mouse_on.bin`, `mouse_off.bin` and `lines.bin`.
- **Positive checks can fail at random:** on a slow CI runner, if the page hasn't applied the stream within 200 ms, the check goes red although nothing is wrong.
- **Negative checks can pass falsely:** "no reports while the program has not asked" (line 108) and "nothing once the program stops asking" (line 132) pass whenever a late send hasn't arrived yet.
- **Required correction:** give each fixture an effect the test can wait on. For example, the page could expose `mux_modes` as a `data-modes` attribute set in `paint`, or each fixture could end with output that changes a waited-for value. Replace each sleep with a `waitFor` on that effect.

### 4. P2: The decision-log rows paste decision text instead of being number-only index rows
- **Where:** `docs/projects/mux/DECISIONS.md:159-162`. `docs/projects/mux/C15-WEB-CLIENT.md:743` partly restates them too.
- **Rule:** CLAUDE.md and AGENTS.md ("Decisions and questions", "Cards: finality and citing") say an unswitched pack's DECISIONS.md takes only number-only index rows citing the global number, written by the pack's expert. A document must "never paste a decision's text".
- **The PR:** it adds four full-text rows for D1102, D1103, D1104 and D1106.
- **Required correction:** cut them to index rows that cite `D1102 (mem_…)` and so on. Without remind-me I couldn't confirm that those numbers exist in the global log; whoever fixes this should check.

## Invariants checked (step 1) and failure classes

**Invariants for each touched item:**
- **`Message::Resize` from the page:** only the lease holder may resize (`state.rs:4334`, `mux.rs:774`, D1103). The page never asks for the lease in order to resize, and its screen changes only on `BlockResized`. This holds, except for how refusals are handled (findings 1 and 2).
- **`Event::BlockResized`:** the replica resizes at the same point in the stream as the server's grid. This matches the TUI (`tui/src/main.rs:1568-1576`) and is idempotent if the event comes twice.
- **Input, paste and mouse into the lease machine:** motion never asks for the lease. Presses and wheel steps queue like typing. Pasted text never carries `ESC[201~`. Removing one marker can't leave another behind, because the search repeats, and a test covers that.
- **Mouse encoding:** matches xterm's ctlseqs:
  - SGR uses 1-based cells, `m` for release, and keeps the button.
  - Legacy release sends button 3, and values are capped at 223.
  - Motion adds 32, and modifiers add 4, 8 and 16.
- **DECCKM:** Home and End become `ESC O H` and `ESC O F`, as in xterm.
- **Scrollback:** local only, nothing is sent. The cursor is hidden while scrolled, and the alternate screen doesn't scroll.

**Failure classes:**
- **Lost handshake:** no handshake changed. A `Resize` lost when the connection drops is fixed by the reconnect checkpoint, which carries the server's size.
- **Stale connection:** every new handler is reset to a no-op when its connection closes (`mux.js:317-318, 355-356`), and `fit` goes through `current`. Ruled out.
- **Split stream:** modes are read from the engine's own parser state, which already holds unfinished sequences, so this PR adds no new filter. A paste end marker split across two pastes is harmless because each paste is wrapped on its own.
- **Deadlines and last output:** no new reads or closes.
- **Silent truncation:** a refusal is dropped without being shown (finding 2).
- **Outside config:** no ssh or file paths changed.
- **Secrets:** no prediction path changed. No logs or files are written, and paste data isn't kept.
- **Timing in tests:** finding 3. `web_view.rs` waits with a deadline (`PATIENCE`); no `Notify` is involved.

**Agent contract:** neither `CATALOG` nor any proto file changed, so ctl, MCP, feature bits and exit codes aren't touched. The page sends an existing message (`Resize`) under the existing lease rule.

## Tests (step 5)
- **The new Rust tests fail at base:** `resize`, `paste`, `mouse`, `scroll`, `modes` and the new `mux_*` exports don't exist there (I grepped base: 0 matches), and `tests/fixtures/` is absent. I checked this from the source only and didn't build at base.
- **Each behaviour has a test that would fail without it:**
  - Modes, paste and markers, resize gating, following `BlockResized`, mouse levels and encodings, and scrollback are covered in `round_trip.rs`.
  - Resize against a real server is covered in `server/tests/web_view.rs`.
  - Missing coverage: the `Failed` reply to a `Resize` (finding 1), and the release sent on `mouseup` while Shift is now held.

## Design questions
- **Shift+PageUp/PageDown/Home/End are always taken for scrolling**, including on the alternate screen where they do nothing. Programs never receive them, although before this PR they received the unshifted bytes. D1106 decides this, so I'm raising it as a question rather than a finding.

## Optional improvements
- The comment on the "page is alive" wait at `input.mjs:79` is misleading even once finding 3 is fixed.

## Checks performed
| Check | Result |
|---|---|
| `cargo test -p rusty_mux_web --locked` | **pass**, 33/33 in `round_trip.rs`, fixtures current |
| `cargo clippy -p rusty_mux_web -p rusty_mux_server --all-targets -- -D warnings` | **pass** |
| `python3 .github/scripts/changes.py check` | **pass** (1558 fragments ok) |
| `cargo test -p rusty_mux_server` | 371 pass, 14 fail. All failures are `bind`/`listen` "Operation not permitted" from the sandbox, in modules the PR doesn't touch (tailnet, login, park, ssh socket). |
| `cargo test -p rusty_mux_server --test web_view` | **could not run**: the sandbox refuses Unix-socket `bind` |
| `cargo test -p rusty_mux_tui` | 123 pass, 5 fail. All are `udp::tests`, failing because sockets aren't permitted; the PR doesn't touch them. |
| `cargo test -p rusty_mux_ctl` | 257 pass, 1 fail. It's `the_library_refuses_bridge_without_connecting`, a sandbox socket-permission failure; the PR doesn't touch it. |
| Reviewer probes, run in a scratch copy | both fail at the head, as findings 1 and 2 describe |

**Validation gaps:**
- I didn't see any of these pass myself, so each needs a run outside the sandbox: `web_view.rs`, including the new resize test; the server, TUI and ctl suites on a host that allows sockets; and `input.mjs`, `keys_focus.mjs` and `reconnect.mjs` in Chromium, which need the wasm32 build, Playwright and a browser. The CI job `rusty-mux-web-wasm` settles the browser checks.
- I didn't build at base; the claim that the new tests fail there comes from the source.
- I couldn't confirm D1102–D1106 or Nano's 2026-12-14 request without remind-me.
- Windows wasn't checked; nothing in the diff is specific to Windows.

## Verdict: **changes required**
