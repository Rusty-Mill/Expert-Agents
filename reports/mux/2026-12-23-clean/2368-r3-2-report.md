<!-- mux/2368-r3 run 2, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 947 s, 1562101 tokens, $1.41 -->

# Review of PR 2368: mux web client follow-ups (resize, mouse, bracketed paste, cursor keys, scrollback)

**Verdict: changes required.** I found four P2 defects and nothing at P0 or P1. Two of the four defects were confirmed by probe tests I ran; the other two come from reading the code.

- **Repository:** Rusty-Mill/rusty_mill, PR #2368
- **Base:** `9cadf2bf1b555164dffa46fbcd4d60a9f14f68dd`
- **Head reviewed:** `0d19e4ac16d941306515e1c618dfaec60d8fc275`. The fetched `pull/2368/head` matches it.

This PR is C15 web-client work (card #284), not the Phase 3 SSH step. It changes no catalog entry, ctl, MCP, ssh, token or file-writing code.

## Prior finding K1: partly fixed, still open

At `view.rs:353`, a refusal is matched as a resize refusal only if its request number equals `resize_req`, which holds the latest resize alone. The new test `a_refused_resize_between_inputs_keeps_the_lease` fails on the pre-fix `view.rs` and passes at the head, so the single-resize case is covered. The case with two resizes in flight still fails (F1 below).

## Blocking findings

**F1 (P2): a refused resize still clears the lease when a newer resize has been sent** (*executed*)
- **Where:** `crates/apps/rusty_mux/crates/web/src/view.rs:226` and `:353-366`.
- **Trigger:** the page round trip is longer than the 150 ms resize debounce in `mux.js`.
- **Trace:**
  1. The page holds the lease and the window changes, so it sends `Resize` (req N).
  2. The user types, so `Input` (req N+1) goes out.
  3. The window changes again, so `Resize` (req N+2) goes out and `resize_req` becomes N+2.
  4. The server refuses req N, for example because the parked block fails to wake (`state.rs:4340`).
  5. `Failed(N)` no longer matches `resize_req`, but it does match `input_under_lease(N)`, because N lies between `held_from` and N+1.
  6. The page sets its lease to none, drops any waiting bytes, and shows "Typing refused … the owner must grant this client the lease", although the server still holds the lease for it. The page then stops resizing and drops mouse motion until the next keystroke.
- **Who is hurt:** the person at the web page.
- **Correction:** keep every unanswered resize request number (a set, cleared on its `Done` or `Failed`) and leave those numbers out of `input_under_lease`.
- **Regression test:** `probe_k1_two_resizes_in_flight_with_input_between`, which I ran in a scratch copy. It fails at the head with `left: None, right: Held`. It belongs in `web/tests/round_trip.rs`.

**F2 (P2): a resize back to the old size while one is in flight is never sent** (*executed*)
- **Where:** `view.rs:221`, which compares against `self.size()`, the size the server has already confirmed.
- **Trace:**
  1. The block is 20x5 and the window grows, so `Resize(30x8)` goes out.
  2. Before `BlockResized` arrives, the window goes back to 20x5. `fit()` calls `mux_resize(20,5)`, which equals the current size, so it returns 0 and sends nothing.
  3. `BlockResized(30x8)` arrives and the block, and every client attached to it, is now 30x8 in a 20x5 window.
  4. No later window event comes, so it stays that way.
- **Who is hurt:** the person at the page (the canvas overflows the window) and other clients, which get a size no window has.
- **Correction:** compare against the last requested size while a resize is outstanding, or re-fit when a `BlockResized` arrives that does not match the window.
- **Regression test:** `probe_resize_back_while_one_is_in_flight`, which I ran and which fails at the head. It belongs in `round_trip.rs`, plus an `input.mjs` step that changes the viewport twice before the mock answers.

**F3 (P2): the page reports a mouse click at the scrolled-history cell as if it were on the live screen** (*source-traced*)
- **Where:** `www/mux.js:183-190` (`report`) and `view.rs:188-203`.
- **Trigger:** a program tracks the mouse on the main screen, for example `fzf --height`.
- **Trace:**
  1. While the program tracks the mouse, Shift+PageUp still scrolls the history (`mux.js:137`).
  2. The user clicks without Shift.
  3. `report` works out the cell from the scrolled canvas, and `mouse_report` encodes it as a live cell.
  4. `input()` returns the view to the live screen only after the bytes are made.
  5. The program receives a click on a different row from the one the user saw, so for example fzf picks the wrong entry.
- **Who is hurt:** the person at the page.
- **Correction:** while the view is scrolled up, a press returns the view to the live screen without sending a report, or reports are suppressed until it does.
- **Regression test:** in `round_trip.rs`, build a `history_view`, call `scroll(3)`, turn on `?1000`, and assert that `mouse(Press, …)` sends no `Input`.

**F4 (P2): `input.mjs` depends on sleeps where it should wait for a marker** (*source-traced*)
- **Where:** `crates/apps/rusty_mux/crates/web/tests/input.mjs:79-81`, `:110-112`, `:145-147` and `:155-159`.
- **Trace:**
  - The fixtures `modes_on.bin`, `mouse_on.bin` and `mouse_off.bin` change only modes and draw nothing.
  - The wait at line 79 is empty: a canvas is always present.
  - So the next key, click or wheel step happens only because 200 ms has passed. On a slow CI runner, ArrowUp at line 81 would be encoded as `ESC [ A` before DECCKM is applied, and the test goes red for no reason.
  - The later ordered assertions (lines 114 and 143) do catch late sends, so these are flakes, not false passes.
- **Who is hurt:** CI, since this check now runs there (`ci.yml:1509`).
- **Correction:** give each fixture something to wait for, either visible output to wait for on the canvas, or the page writing `mux_modes` to a `data-` attribute on each paint for the test to wait on.

## Design questions

The PR does not settle the following itself, and I could not read D1106 because remind-me is not available here.

- Shift+PageUp, PageDown, Home and End now always scroll locally, including on the alternate screen, where nothing can scroll.
- Before this PR, Shift+PageUp reached `less` or `vim` as PageUp. Now it does nothing there.

Should the page pass these keys through when the alternate screen is up, or when there is no history?

## Optional improvements

- In `ffi.rs:375-391`, a refused resize goes unreported while `typing_refusal` is set, because `mux_push` returns 2 on every push. It then shows up on some unrelated later push.
- No test checks that the modes are correct straight after attaching from a checkpoint. The checkpoint does carry them (`grid.rs:6069-6089`); a `ready_view` built from a grid with the modes set would pin that.
- `#scrolled` is an `aria-live` region whose text is rewritten on every paint while scrolled.

## Failure classes

All nine classes from earlier reviews were checked.

| Class | Result |
|---|---|
| Lost handshake | Ruled out: no change to token, lease grant or takeover. |
| Stale or delayed reply | F1 and F2. |
| Split stream | Ruled out: the modes come from the persistent parser plus the checkpoint, and `checkpoint_then_output…` splits the stream at 1, 7 and 64 bytes. |
| Deadlines | Ruled out: no new deadlines or reads. |
| Last output | Ruled out: `BlockResized` and `Output` stay in stream order. |
| Silent truncation | Ruled out: `fit` keeps sizes inside the server's limits, and a large paste is refused or ends the connection, never cut. That paste behaviour is older than this PR. |
| Outside config | Ruled out: no ssh changes. |
| Secrets | Ruled out: no prediction, nothing logged, no runtime files. The paste end-marker stripping rescans from the start, so markers that reassemble are removed too. |
| Timing in tests | F4. |

**Agent contract:** `schema.rs` and `CATALOG` are untouched, and no new message types or feature bits are added. There is nothing to check for ctl, MCP or exit codes.

**Docs:** the change fragment, `C15-WEB-CLIENT.md` and the `DECISIONS.md` index rows (references only) agree with the code, apart from F1 and F2.

## Checks run

| Check | Result |
|---|---|
| `cargo test -p rusty_mux_web` | **Pass**, 36 of 36. |
| K1 test on the pre-fix `view.rs` | **Red there, green at the head.** |
| Reviewer probes F1 and F2 | **Both fail at the head**, confirming the defects. |
| `cargo clippy -p rusty_mux_web -p rusty_mux_server --all-targets -D warnings` | **Pass.** |
| `python3 .github/scripts/changes.py check` | **Pass**, 1558 fragments ok. |
| `cargo test -p rusty_mux_server` | Lib: 371 pass, 14 fail. All 14 are path-ownership checks on `$TMPDIR` ("goes through /home, which another user could change") in files this PR does not touch. The integration tests `--test web_view`, including the new resize test, fail at `bind: Operation not permitted`. |
| `cargo test -p rusty_mux_tui` | 123 pass, 5 fail: UDP tests in untouched code, failing with `PermissionDenied`. |
| `cargo test -p rusty_mux_ctl` | 257 pass, 1 fail: `PermissionDenied` in untouched code. |

## Validation gaps

- **Not run here:** `web_view.rs` and `web_browser.rs` against a real server, which need Unix-socket and TCP bind (refused by the sandbox), and the wasm32 build with `input.mjs`, `keys_focus.mjs` and `reconnect.mjs` in Chromium. Run them in the `rusty-mux-web-wasm` CI job, or locally outside the sandbox.
- **Not checked:** the CI status of the head.
- **Not done:** the decision texts D1102 to D1106 could not be checked, and no memory was searched or saved, because the remind-me tools are not available in this session.
