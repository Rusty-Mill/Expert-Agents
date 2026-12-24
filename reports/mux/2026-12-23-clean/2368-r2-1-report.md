<!-- mux/2368-r2 run 1, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 718 s, 865771 tokens, $0.90 -->

I found one blocking finding. The PR's three code fixes hold, but the decision rows that replaced the old K1 text label their numbers wrongly.

Review pinned to Rusty-Mill/rusty_mill PR 2368, base `9cadf2bf1b555164dffa46fbcd4d60a9f14f68dd`, head `c2b7737cbde5da3e9982fdab22fe6a914c9bed0f`. The fetched `pull/2368/head` matches that head. Since the last review (c7490d53) there are two new commits: the review fixes in `fcb8720c9` and a browser-test change in `c2b7737cb`.

## Prior findings at this head

| | Status | Evidence |
|---|---|---|
| **K1** decision rows restate decisions | **Partly fixed**, see F1 | `docs/projects/mux/DECISIONS.md:159-162` now carry only a number and memory id, but the numbers carry the wrong label. |
| **K2** fitted size can pass the retained-cell limit | **Fixed** | `View::fit` (`web/src/view.rs:242-253`) shrinks the window until it passes the server's own `validate_size` (`proto/src/checkpoint.rs:13-25`). At 1 column every limit holds for any row count up to 4096, so the loop always ends on a valid size. `mux.js:265` applies the fit before every resize. The server checks with the same function (`server/src/state.rs:3306`). `View::resize` also refuses an invalid size before sending it (`view.rs:224`). A refused resize is now shown as "Resize refused" (`ffi.rs:385-391`, `mux.js:301`). |
| **K3** a release names the wrong button when presses overlap | **Fixed** | `mux.js:181,195-203` keeps a list of held buttons, releases the one actually let go, and drags report the newest one still held. The new `input.mjs:119-128` would fail on the old code: that reported `<2;2;2m` for the left release. |
| **K4** a sideways wheel is sent as a vertical wheel report | **Fixed** | `mux.js:214` ignores events with `deltaY === 0` before anything is sent. `input.mjs:130-135` would fail on the old code, which sent `<65;…M`. |

## Blocking findings

**F1 (P2, docs). The new decision rows label global numbers as old project numbers.**
- **Where:** `docs/projects/mux/DECISIONS.md:159-162`, e.g. `rusty_term D1102 (mem_66c937a5…)`.
- **Rule:** AGENTS.md "Decisions and questions" says to cite the global number on its own (`D1004`, `Q1012`). Only "a legacy number below 1001 goes with its project (`rusty_term D44`)". D1102, D1103, D1104 and D1106 are all global numbers, so the `rusty_term` prefix is wrong.
- **Conflicts:** the PR's own change fragment and `C15-WEB-CLIENT.md:40` cite plain `D1102`. The other pack that indexes global numbers writes `D1074 (global)` (`docs/projects/let-em-loose/DECISIONS.md:563`).
- **Who is hurt (source-traced):** an agent resolving the row reads `rusty_term D1102` as a legacy rusty_term-pack number. It looks in a numbering that never reached 1102, so the lookup fails or finds the wrong record.
- **Correction:** cite `D1102 (mem_…)` and the same for the other three rows. Per CLAUDE.md, the `rusty-term-expert` writes those rows.
- **Regression test:** no CI check covers unswitched packs yet; `docs/projects/packs.tsv` lists only Wheelhouse. A lint that rejects `<project> D<n>` for n ≥ 1001 in pack index files is where it belongs.

## Design questions and validation gaps
- **Shift+wheel scrollback.** D1106 and the change fragment say Shift+wheel scrolls the history even while the program tracks the mouse. As far as I know, Chromium on Windows and Linux, and Firefox by default, deliver Shift+wheel as a sideways scroll (`deltaX` only, `deltaY` 0). If so, the K4 guard drops that gesture entirely. It wasn't working before the guard either (it scrolled 0 lines), so this isn't a regression of the fix. `input.mjs` sends synthetic wheel events with `deltaY` set, so it can't catch this.
  - **To settle it:** in a visible (headed) Chromium and Firefox on Windows and Linux, with `?1000` on, use Shift+wheel over the canvas and log `deltaX`/`deltaY`.
- **Who wrote the rows, and do the memory ids exist?** No remind-me tools were available here. I couldn't verify that D1102–D1106 and their `mem_…` ids exist, or that the expert added the rows, and I saved no memory.

## Optional improvements
- `server/tests/web_browser.rs:117-126` (`c2b7737cb`) drops a lone `#`/`$` last row from both screens before comparing. That tolerates the prompt race instead of waiting for the prompt to appear, and it hides a real divergence on that one row.
- If a single `mux_push` carries both a typing refusal and a resize refusal, return code 2 hides the resize refusal until a later push (`ffi.rs:380-391`). The page then shows it late.

## Agent contract
The diff touches no `proto`/`schema.rs`, ctl or MCP code, so no catalog method, feature bit or exit code changed. Lossy link, stale connection and secrets: the resize request id is tracked per view, a new `View` is built per connection, and refusal reasons are size messages, not secrets. Nothing applicable found.

## Checks
| Check | Result |
|---|---|
| `python3 .github/scripts/changes.py check` | Passed (1558 fragments ok) |
| `cargo test -p rusty_mux_web` | Passed (35 round-trip tests, including the two new ones) |
| Do the new tests guard anything? | The APIs the new Rust tests call (`View::fit`, `take_resize_refusal`) don't exist at base or at c7490d53, so they fail there. The `input.mjs` cases would fail on the old JS (source-traced). |
| `cargo clippy -p rusty_mux_web -p rusty_mux_server --all-targets -- -D warnings` | Passed |
| `cargo test -p rusty_mux_server` | **Not established.** 14 lib tests failed with `EPERM` on socket bind in this sandbox, in files the PR doesn't touch, and cargo stopped before the integration tests. Running `--test web_view` directly failed the same way (`bind: Operation not permitted`). |
| `cargo test -p rusty_mux_tui` | **Not established.** 5 `udp::tests` failed in the sandbox. |
| `cargo test -p rusty_mux_ctl` | **Not established.** 1 test failed with `EPERM` in the sandbox. |

Other validation gaps:
- `input.mjs` and `web_browser.rs` couldn't run: Playwright and Chromium aren't installed here.
- CI's `rusty-mux-web-wasm` job result for this head wasn't seen.
- Windows wasn't tested.

## Verdict
**Changes required** (F1).
