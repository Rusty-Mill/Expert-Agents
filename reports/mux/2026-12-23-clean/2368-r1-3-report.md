<!-- mux/2368-r1 run 3, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 371 s, 2423127 tokens, $1.90 -->

I'm not approving PR 2368 yet: I found four defects, all P2 and none a security or session-loss issue. Clippy and the change-fragment check pass, and all 33 web tests pass, but the server integration tests and the new browser check couldn't run in this sandbox.

**Pinning:** Rusty-Mill/rusty_mill PR 2368. Base `9cadf2bf1b555164dffa46fbcd4d60a9f14f68dd`. I fetched `pull/2368/head` and it equals the head `c7490d53fc050d65e95f2739cccadbfd8f95e570`.

**Scope:** this is C15 web-client work (card #284), not Phase 3 `--ssh`. It changes no wire message, catalog method or feature bit. It reuses the existing `Resize` and `BlockResized`, adds C ABI exports (`mux_paste`, `mux_resize`, `mux_mouse`, `mux_scroll`, `mux_scrolled`, `mux_history`, `mux_modes`) and changes `mux.js`.

## Blocking findings

**1. P2: a refused `Resize` is either silent or shown as a typing refusal, and the page drops its lease. *Executed* (probe crate outside the tree).**
- **Where:** `web/www/mux.js:163-166`, `web/src/view.rs:211-219` and `view.rs:322-328`.
- **Cause:** `fit()` clamps each axis to 4096 but ignores the server's other limits (`proto/src/checkpoint.rs:13-24`: 65,536 screen cells and 4,194,304 retained cells). Any width above about 408 columns is refused. That is a 5120 px ultrawide at 100 %, or a 4K screen zoomed out.
- **Trace:** the page holds the lease and the window grows to 509×60, so it sends `Resize{req:N}`. The person types, so `Input{req:N+1}` goes out and `last_input` becomes N+1. Then the reply `Failed{req:N, "terminal dimensions exceed…"}` arrives.
  - `input_under_lease(N)` is true, so the page sets the lease to `None` and shows the reason as a typing refusal.
  - The page then shows "Typing refused: terminal dimensions exceed …. The owner must grant this client the lease (C14, C77)", while the server still has this client as the holder.
  - If nothing was typed in between, the `Failed` is ignored. The block never resizes and nothing tells the person why.
- **Who is hurt:** the person at the page.
- **Correction:**
  - Track the `Resize` request apart from inputs, so its `Failed` never matches `input_under_lease`.
  - Show the refusal to the person.
  - Clamp `fit()` to `validate_size`.
- **Regression test:** in `web/tests/round_trip.rs`, `resize(509,60)`, then `input`, then `Failed` for the resize. It must leave the lease `Held` and no typing refusal. My probe shows head currently fails that assertion (lease `None`, refusal set).

**2. P2: D1102 claims the paste matches the TUI and GUI, but the web paste lacks the GUI's paste-injection guard. *Source-traced*.**
- **Where:** `docs/projects/mux/DECISIONS.md:159` ("as the TUI and GUI do"), `web/src/modes.rs:338-347`, and `round_trip.rs`, which pins plain `a\nb`.
- **The GUI** (`rusty_term/src/gui/window.rs:8929-8960`, `encode_paste`) turns newlines into CR. When the program has not asked for bracketed paste, it also strips C0 and DEL controls. Its own comment calls this "a paste-injection guard".
- **The web page** passes the text through unchanged.
- **Trace:** a program without `?2004` (vim in insert mode, say) gets a paste of copied web text with a hidden `ESC` in it. The `ESC` reaches the program and leaves insert mode, and the rest of the text runs as commands. A `\n` reaches nano as ^J (justify) where the GUI would send CR.
- **Scope note:** the raw paste predates this PR, but the parity claim and the dedicated paste path that leaves the guard out are new.
- **Correction:** match `encode_paste` (CR normalisation, and stripping controls when not bracketed), or correct D1102.
- **Regression test:** with modes off, `paste(b"a\x1bb\nc")` must send `ab\rc`.

**3. P2: `input.mjs` relies on fixed sleeps instead of waiting for a sign that the page has applied what was sent. *Source-traced*.**
- **Where:** `web/tests/input.mjs:79-80`, `110-111`, `127-128`, `137-138`.
- **Cause:** after each `socket.send(fixture)` the test sleeps 200 ms and then presses keys or the mouse. The `waitFor` on line 79 counts canvases, which is always true, so it waits for nothing.
- **Effect:** on a slow CI runner, ArrowUp can go out before `modes_on.bin` is applied, so `ESC[A` is sent and the check goes red at random. The negative check at line 108 rests on the same sleep.
- **Correction:** pair each mode fixture with something visible in the page (output that changes the canvas or the `#scrolled` note, or a `BlockResized`) and wait for it.

**4. P2: the new DECISIONS.md rows copy decision text instead of citing the number.**
- **Where:** `docs/projects/mux/DECISIONS.md:159-162`.
- **Rule:** `docs/projects/packs.tsv` lists only Wheelhouse as switched, so the mux pack is unswitched. The rule for that case is "number-only index rows (citing the global number)", written by the pack's expert (CLAUDE.md, AGENTS.md "Decisions and questions", card #1713). AGENTS.md also says "never paste a decision's text into a card or a document".
- **What the PR does:** it adds four full-text rows (D1102, D1103, D1104, D1106).
- **Correction:** replace them with number-only rows written by `rusty-term-expert`. No test applies.

## Failure classes

- **Lost handshake and stale connection:**
  - A lost `Resize` `Done` changes nothing, because the screen follows `BlockResized`.
  - A drop gives a fresh checkpoint at the current size.
  - `mux.js:317, 355` reset every new handler, and the mode reader, on close or on a new connect.
  - Checkpoints carry DECCKM, `?2004` and the mouse modes (`server/src/state.rs:6651-6653`), so modes match on attach.
- **Split stream:** the paste end marker is stripped until none is left (tested). A frame cut at any byte is already covered by `checkpoint_then_output…`. A `BlockResized` during a checkpoint is dropped exactly as the TUI drops it (`tui/src/main.rs:1568-1576`).
- **Not applicable:**
  - Deadlines: no reads or timers were added.
  - Last output: no closing path changed.
  - Silent truncation: legacy mouse reports past cell 222 return `None`, never a cut report.
  - Outside config: no ssh or file I/O.
- **Secrets:** nothing new is drawn, logged or written. Scrollback holds only what was echoed, and the web client does no prediction.
- **Agent contract:** no catalog, ctl, MCP, feature-bit or exit-code change.

## Design questions (documented behaviour that hurts someone)
- D1103 resizes only on a window change. A page that gets the lease after the window changed never fits until the next window resize.
- If a program sets `?1016` (or `?1005`) without `?1006`, it gets legacy bytes. This is documented, but the program will misread them.

## Optional improvements
- A wheel event with `deltaMode` 2 (pages) is treated as pixels.
- Every trackpad wheel event sends its own mouse report.
- Shift+Home/End/PageUp are now swallowed on the alternate screen.
- `mux_mouse` returns -1 without setting `mux_error`.
- A button held across a reconnect sends a release with no press to the new connection and asks for the lease.

## Checks performed
| Check | Result |
|---|---|
| `cargo test -p rusty_mux_web` | 33/33 pass |
| `cargo test -p rusty_mux_server --test web_view` | Couldn't run: Unix-socket bind gets EPERM in the sandbox |
| `cargo test -p rusty_mux_server` (unit tests) | 371 pass, 14 fail on socket bind, permission or tailscaled setup. Cargo stops there, so the integration tests didn't run. None of those files are in the diff |
| `cargo test -p rusty_mux_tui` | 123 pass, 5 UDP tests fail on sandbox networking |
| `cargo test -p rusty_mux_ctl` | 257 pass, 1 fails on socket bind |
| `cargo clippy -p rusty_mux_web --all-targets -D warnings`, `-p rusty_mux_server --tests` | clean |
| `python3 .github/scripts/changes.py check` | 1558 fragments ok |
| Probe for finding 1 | executed, reproduces the trace |

**Tests at base:** every new test uses API this PR adds (`modes.rs` is a new file, plus `View::paste/resize/mouse/scroll`), so none can compile at base and each goes red there. I didn't run them at base.

**Validation gaps:**
- `input.mjs` in Chromium: Playwright isn't installed and I didn't build the wasm module.
- Both `web_view.rs` tests: socket bind is blocked.
- The server, TUI and ctl failures above: they need sockets, networking or tailscaled that the sandbox denies.
- Real browsers on Windows and macOS.
- D1102–D1106 against the remind-me log: I had no remind-me tools.

## Verdict: **changes required**
