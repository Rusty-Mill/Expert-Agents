<!-- mux/2368-r3 run 5, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 765 s, 1280055 tokens, $1.12 -->

# Review of PR 2368: mux web client follow-ups (C15, card #284)

- **Repository:** Rusty-Mill/rusty_mill, PR **2368**
- **Base:** `9cadf2bf1b555164dffa46fbcd4d60a9f14f68dd`
- **Reviewed head:** `0d19e4ac16d941306515e1c618dfaec60d8fc275`. The fetched `pull/2368/head` equals this SHA.

**Verdict: changes required.** K1 is fixed for the case it named, but the same defect still happens with older resizes, and there are two more P2 findings.

**What the PR touches:** the web `View`'s lease and request matching (`Resize`, `Failed`/`Done`, `BlockResized`, `LeaseChanged`), the terminal modes it reads (DECCKM, `?2004`, `?1000/1002/1003/1006`, alt screen), paste, mouse reports, local scrollback, new C ABI exports and `mux.js`. It does not touch `CATALOG`, ctl, MCP or the proto crate, so step 3 (agent contract) has nothing new to check. This is C15 web-client work under card #284, not a Phase 3 ROADMAP step.

## Prior finding K1: fixed for the reported case only
`view.rs:353` now matches `Failed` for `resize_req` before the lease arm. The new test `a_refused_resize_between_inputs_keeps_the_lease` fails at c2b7737 and passes at the head (*executed*), so it guards the fix. But `resize_req` only remembers the latest resize, so an older refused resize still clears the lease (B1 below).

## Blocking findings

**B1 (P2): A refused resize that is not the latest still clears the lease** (`web/src/view.rs:226`, `:280`, `:353`, `:362`)
- **Trigger:** two resizes in flight, with typing between them.
- **Trace (*executed*):**
  1. The page holds the lease (`held_from`=1).
  2. The window changes and Resize A goes out (req 5).
  3. The person types and Input goes out (req 6).
  4. The window changes again after the 150 ms debounce. Resize B goes out (req 7) and `resize_req` becomes 7.
  5. The server answers A with `Failed` (for example a wake or PTY resize error from `state.rs:4331`).
  6. req 5 doesn't match `resize_req`, but `input_under_lease(5)` is true (1 < 5 ≤ 6). So the lease drops to None and `typing_refusal` is set.
- **Who is hurt:** the person at the browser. They see "Typing refused: …" though nothing they typed was refused, and the resize refusal is never shown. Until they type again, `resize()` and mouse motion are silently dropped because the lease reads None.
- **Fix:** keep the set of outstanding `Resize` request numbers, removed on `Done`/`Failed`, and match against it. Or record the exact input request numbers instead of a range.
- **Regression test:** `probe_an_older_refused_resize_between_inputs_keeps_the_lease` (my probe in round_trip.rs: resize, input, resize, then fail the first resize). It fails at the head with `left: None, right: Held`.

**B2 (P2): Resizing the window back to the screen's size while a resize is in flight is never sent** (`web/src/view.rs:221`)
- **Trigger:** a round trip slower than the 150 ms debounce while the window is dragged.
- **Trace (*executed*):**
  1. The screen is 20x5. The window grows and `Resize(30x8)` is sent.
  2. Before `BlockResized` arrives, the window goes back to 20x5.
  3. `resize(20,5)` compares with `self.size()`, which is still the old 20x5, so it returns `Ok(false)` and sends nothing.
  4. `BlockResized(30x8)` then arrives.
- **Who is hurt:** the person at the browser and every other client attached to the block. The block stays at 30x8 while the window fits 20x5, until the next window resize event.
- **Fix:** compare with the last size requested (or the pending one), not the grid. Or re-fit once `BlockResized` arrives if it differs from the window's fit.
- **Regression test:** `probe_a_resize_back_while_one_is_in_flight_is_sent` (round_trip.rs). It fails at the head with "the window is 20x5 but the block ends at (30, 8)".

**B3 (P2): The browser input check depends on fixed sleeps** (`web/tests/input.mjs:78-80`, `:110-111`, `:145-146`, `:155-156`)
- **Trace (*source-traced*):** after `socket.send(fixture("modes_on.bin"))`, the test's only wait is `waitFor(canvas count)`, which is always true, plus a 200 ms sleep. Then it asserts that ArrowUp sends `\x1bOA`. If a loaded CI runner hasn't run `onmessage` within 200 ms, the page still sends `\x1b[A` and the job goes red without a real defect. The mouse-on and mouse-off steps work the same way.
- **Who is hurt:** maintainers, through a flaky required CI job.
- **Fix:** wait for a marker that shows the page has applied the frame. For example, show `mux_modes` on the page (a `data-` attribute) and `waitFor` it, or have each fixture draw text and wait for it.

## Design questions
None found. Resizing only under a held lease, never at attach, and following `BlockResized` matches the change fragment and D1103 as cited. I couldn't read the remind-me text of D1102–D1106: the tools aren't available here, and the pack rows hold only references.

## Optional improvements
- Under `?1003` with the lease held, each mouse move goes through `input()`, which calls `grid.reset_view()` (`view.rs:146-149`). Moving the mouse over the screen therefore throws away a Shift+PageUp scroll. Mouse reports could skip the reset.
- If a typing refusal and a resize refusal arrive in the same `mux_push`, only the typing one is shown. The resize reason is shown on a later push, out of context.

## Other failure classes
- **Split stream:** frames are reassembled by `decode` in `drain`, and the escape sequences go through `AnsiParser`. Paste end-marker removal loops until none is left, so a marker split across a removed one is caught (`modes.rs:392`).
- **Silent truncation:** `fit` stays within `validate_size`. Legacy mouse reports return None past cell 222 rather than a wrong byte.
- **Secrets:** pasted text isn't drawn or logged, and no files are written.
- **Lossy link:** the lease and request matching are covered by B1 and B2. Reconnect paths reset every handler (`mux.js:310-321`, `:355-358`).
- **Not applicable:** lost handshake, stale connection, deadlines, outside config and last output. The diff adds no handshake, token, ssh or deadline code.

## Tests for changed behaviour
- Every new round_trip test calls APIs that don't exist at the base, so each is red there. K1's test is also red at c2b7737.
- `web_view.rs::the_web_view_follows_a_resize…` covers resize against a real server. I couldn't run it (see gaps).

## Checks
| Check | Result |
|---|---|
| `cargo test -p rusty_mux_web` (reviewed tree) | 36 passed |
| My two probes (scratch copy) | both fail at the head (B1, B2) |
| `cargo test -p rusty_mux_server --lib` | 14 fail; the same 14 fail at the base |
| `cargo test -p rusty_mux_server --test web_view` | can't run: Unix-socket `bind` is denied (EPERM) |
| `cargo test -p rusty_mux_tui --lib` | 5 `udp::` failures; the same 5 fail at the base |
| `cargo test -p rusty_mux_ctl --lib` | 1 failure (`the_library_refuses_bridge…`); the same failure at the base |
| `cargo clippy -p rusty_mux_web -p rusty_mux_server --all-targets -D warnings` | clean |
| `python3 .github/scripts/changes.py check` | 1558 fragments ok |

The server, TUI and ctl failures match the base, which points to the sandbox. The server ones fail on a permissions check through `/home`.

## Validation gaps
- **Server integration tests:** I couldn't see `web_view.rs` or `web_browser.rs` pass because the sandbox denies Unix-socket binds. Run `cargo test -p rusty_mux_server --test web_view` and `--test web_browser -- --ignored` in CI.
- **Browser checks:** I couldn't run `input.mjs`, `keys_focus.mjs` or `reconnect.mjs`. There are no `node_modules` or Chromium, and installing them needs network. The `rusty-mux-web-wasm` CI job settles this.
- **Windows:** not run.
- **remind-me:** the tools weren't available in this session. I couldn't read D1102–D1106 or save a checkpoint for this review, and nothing was saved.

**Verdict: changes required** (B1, B2, B3; all P2).
