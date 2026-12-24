<!-- mux/2368-r3 run 4, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 489 s, 2053112 tokens, $1.52 -->

I re-checked K1 at 0d19e4ac and it is still open, so changes are required. The fix covers only the newest resize. If the window is resized twice and the server refuses the first one, the page still drops its lease. I confirmed this with a probe test that fails at the head.

**Repository:** Rusty-Mill/rusty_mill · **PR:** #2368 · **Base:** 9cadf2bf1b555164dffa46fbcd4d60a9f14f68dd · **Reviewed head:** 0d19e4ac16d941306515e1c618dfaec60d8fc275 (fetched `pull/2368/head`, it matches).

The PR builds the five C15 web-client follow-ups (card #284, D1102–D1106): application cursor keys, bracketed paste, window resize, mouse reporting and local scrollback. It doesn't touch the SSH/remote work, `CATALOG`, ctl or MCP.

## Invariants (step 1)
| Item | Invariant | Prior art |
|---|---|---|
| `Resize` and its `Done`/`Failed` | Only the lease holder may resize (`state.rs:4331-4335`). The answer to a resize must never change the local lease, which only follows the lease ask, inputs under the lease, or `LeaseChanged` (D684, D46). | tmux control mode: `refresh-client -C` sets a per-client size and gets a `%begin/%end/%error` answer for that command alone. mosh sends size as state, with no per-request answer. |
| `Event::BlockResized` | The screen takes the server's size in stream order. The web view does what the TUI does (`tui/src/main.rs:1568-1576`). | — |
| `Input` from paste | Under `?2004` the paste is wrapped in start/end markers and can't contain its own end marker. | tmux `paste-buffer -p` |
| `Input` from mouse | Reports follow `?1000`/`?1002`/`?1003` and the `?1006` encoding, per xterm ctlseqs. | — |
| `AcquireLease` | A press or wheel step asks for the lease; motion alone never does. | — |

## Blocking findings

**F1 (P2), K1 is still open: a refused resize that isn't the newest one revokes the lease.** `crates/apps/rusty_mux/crates/web/src/view.rs:226` and `:353-368`
- **Trigger:** two window resizes at least 150 ms apart (the page waits 150 ms before sending one), any input between them, and the first refusal arriving after the second resize was sent. The input can be a key, or mouse motion under `?1003` (or drag under `?1002`), which is input under the lease. The server refuses a resize on a failed wake, a failed PTY resize, a block with no PTY, or the input gate (`state.rs:4331-4356`).
- **What goes wrong:** `resize_req` only keeps the newest resize's request number. An older resize's `Failed` therefore misses the resize arm. Its number falls inside `held_from..=last_input`, so `input_under_lease` treats it as a refused input.
- **Trace (executed):**
  1. The page holds the lease (`held_from = h`).
  2. Resize r1 is sent (h+1), then input `x` (h+2, so `last_input = h+2`), then resize r2 (h+3, so `resize_req = h+3`).
  3. `Failed{h+1}` arrives. The view sets `lease = None` and `typing_refusal = "no wake"`, and the resize refusal is lost (`None`).
- **Who is hurt:** the person at the page, who holds the lease. They see "Typing refused: no wake. The owner must grant this client the lease" (`mux.js:299`), which is false. Window resizes stop being sent until their next key asks for the lease again.
- **Probe:** a test in a scratch copy, `probe_an_older_refused_resize_between_inputs_keeps_the_lease`, fails at the head. The PR's own `a_refused_resize_between_inputs_keeps_the_lease` passes at the head and fails on c2b7737's `view.rs`, so it does guard the single-resize case.
- **Fix:** track every unanswered resize request (for example a small set filled in `resize()` and cleared by its `Done`/`Failed`), or track input request numbers explicitly. Match a `Failed` against those resize requests before the lease arm. Also correct the comment at view.rs:351-352: only the newest resize was ever matched.
- **Regression test** (`web/tests/round_trip.rs`): resize, input, resize, then `Failed` for the first resize. Assert the lease is still `Held`, `typing_refusal()` is `None`, and the resize refusal is reported.

**F2 (P2), the browser check waits with sleeps, not markers.** `crates/apps/rusty_mux/crates/web/tests/input.mjs:79-80, 111, 146, 156`
- **Trigger:** a slow CI runner, where the page hasn't processed a fixture within 200 ms.
- **What goes wrong:** after each `socket.send(fixture(...))` the test sleeps 200 ms, then asserts behaviour that depends on that fixture being processed. Line 79's `waitFor` counts canvases, which is always 1, so it waits for nothing.
- **Trace (source-traced):**
  - Line 80: if `modes_on.bin` is unprocessed, ArrowUp sends `ESC [ A`, not `ESC O A`, and line 82 goes red.
  - Line 111: with `mouse_on.bin` unprocessed, there is no report and line 114 goes red.
  - Line 146: with `mouse_off.bin` unprocessed, a report is still sent and line 151 goes red.
  - Line 156: with `lines.bin` unprocessed, the one wheel event scrolls 0 lines and line 160 times out.
- **Who is hurt:** CI. These are flakes, not false passes.
- **Fix:** expose a marker the page updates after each push, such as `data-modes` (the `mux_modes` bits) and the history length on `#screen`, set in `paint`. Wait on that value after each fixture instead of sleeping.

## Design questions
- Shift+PageUp, PageDown, Home and End are always kept by the page (`mux.js:681-685`), including on the alternate screen, which has no history. A full-screen program now never gets those keys; before this PR it got the unmodified PageUp/PageDown/Home/End. Should the page pass them through when `mux_modes` bit 5 (alternate screen) is set?

## Optional improvements
- The list of pressed mouse buttons (`down`, `mux.js:720`) isn't cleared when the connection closes. A button held across a reconnect sends its release to the new view without a press.
- `mux_push` returns 3 only when there's no typing refusal in the same push. A resize refusal that arrives with a typing refusal is reported one push later.

## Failure classes (step 2)
- **Lost handshake:** a resize answer is only lost when the connection drops, and a reconnect starts a new `View` that re-asks for the lease (D685). No issue.
- **Stale connection:** the page resets every handler on close and on a new connect (`mux.js:315-317, 355-356`), and the 150 ms resize timer goes through `current`. No issue.
- **Split stream:** decoding pieces of a frame is unchanged, and the modes come from the shared parser (`parser.rs:1401-1420`, mapping checked against `modes.rs:262-275`). No issue.
- **Deadlines and last output:** this PR adds no deadline and no closing path.
- **Silent truncation:** `View::fit` always returns a size the server accepts (`checkpoint.rs:13-24`; `cols=1` stays inside every limit), so `mux_resize` never returns -1 there. A paste over 64 KiB while the lease is being asked for fails as typing did before this PR.
- **Outside config and secrets:** no ssh, token, file or hidden-mode path is touched. Pasted text can't carry the end marker, and `modes.rs:297` loops so a marker formed by removing an inner one is removed too.
- **Timing in tests:** see F2. Nothing here relies on `Notify`.

## Agent contract (step 3)
No `CATALOG`, ctl, MCP, feature-bit or exit-code change, so there is nothing to check.

## Docs (step 4)
The change fragment, C15-WEB-CLIENT.md, the DECISIONS index rows, the `ffi.rs` comments and the page hint match the code, apart from the comment at view.rs:351-352 (F1). The work stays inside the five follow-ups Nano asked for on 2026-12-14. I couldn't read the D1102–D1106 texts because remind-me isn't available here, so they aren't checked against the code.

## Tests (step 5)
All the new `round_trip.rs` tests and `web_view::the_web_view_follows_a_resize…` use APIs that don't exist at the base, so they fail there (compile errors) and guard their behaviour. The missing test is the F1 regression.

## Checks
| Check | Result |
|---|---|
| `cargo test -p rusty_mux_web` | 36 passed; my probe failed (F1) |
| K1 test on c2b7737's `view.rs` | fails, as it should |
| `cargo test -p rusty_mux_server` | lib: 371 passed, 14 failed |
| `cargo test -p rusty_mux_tui` | lib: 123 passed, 5 failed |
| `cargo test -p rusty_mux_ctl` | lib: 257 passed, 1 failed |
| `cargo test -p rusty_mux_server --test web_view` | 2 failed |
| `cargo clippy -p rusty_mux_web --all-targets -D warnings` | clean |
| `cargo clippy -p rusty_mux_server --all-targets -D warnings` | clean |
| `python3 .github/scripts/changes.py check` | 1558 fragments ok |

Every one of those lib and `web_view` failures is the sandbox. Unix-socket binds get `EPERM` (the server endpoint/login/park tests, the ctl bridge test and the `web_view` server start), and private-network UDP and `tailscaled` don't work (the tui `udp::tests`, the server `tailnet::tests`). None of the failing tests is in code this PR touches. Cargo stopped at the first failing lib target, so the server, TUI and ctl integration tests mostly never ran.

## Validation gaps
- **Server, TUI and ctl suites, including `web_view`:** they need a host where Unix sockets and UDP bind, such as CI's runners.
- **`input.mjs`, `keys_focus.mjs`, `reconnect.mjs` and `web_browser --ignored`:** there's no `wasm32-unknown-unknown` target or Playwright here. Settle them with the `rusty-mux-web-wasm` CI job at this head.
- **CI status at this head:** not checked.

**Verdict: changes required** (F1, F2).
