<!-- mux/1251-r1 run 1, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 503 s, 3675896 tokens, $2.52 -->

# Review of PR 1251: rusty_mux keeps a reconnecting client through a lost handshake

**Verdict: changes required.** There is one P1 that a person hits, plus several P2s (wrong docs and missing tests). The server's orphan and generation handling itself looks sound. The sandbox blocked Unix-socket `bind`, so no socket-level test could run here (details under "Checks").

- **Repository:** Rusty-Mill/rusty_mill, PR #1251
- **Base:** `d05170b8cc082cffaf6c348411e82bea84b9632d`
- **Head reviewed:** `55d4bbf92e2d5f8f1b12aa0ffeddf57775fe0375`. I fetched `pull/1251/head` and it matches. The PR is one commit.

## Invariants checked (step 1)

| Item touched | Invariant | Prior art | Holds? |
|---|---|---|---|
| `Hello{takeover}` / `Welcome{token}` (`connect`, `takes_over`) | If a Welcome that rotates the token is lost, the client still holds a token the server accepts (lost-handshake class, #1243; DECISIONS row 41) | mosh resends the state until the peer acknowledges it, so the sender never forgets a state the receiver may still hold | Only if the client sent a request after its last Welcome (see P2-1) |
| Ending a connection (`disconnect`, `expire`, `ORPHAN_GRACE`) | Only the connection that orphaned a client can expire it; a takeover during the grace cancels that expiry | mosh's server keeps the session with no timeout; tmux `-CC` has no resume | Yes. `Rc::ptr_eq` on the cancel handle acts as a generation check (`state.rs:251-257`) |
| `State::request` confirming a token | A request counts only from the connection that currently serves the client | — | Yes. `serve` checks `served_by` before every request (`conn.rs:62`) |
| `Disconnect` (C33) | Can end any client except itself, orphans included | — | Yes (`state.rs:524`), but untested |
| `list` client entries / `client-disconnected` | Accurate to the C33 docs ("a client entry per connection") | — | No. Orphans are listed, and `client-disconnected` arrives 30 s late (P2-2) |
| TUI clean exit (Detach) | A clean exit frees leases at once | — | Yes |
| TUI lease ownership | The focused pane gets the lease once it is free (DECISIONS row 33) | — | No, once an orphan has held it (P1-1) |

No catalog method, ctl command or MCP tool changed. No feature bit was added (`TAKEOVER`, bit 19, already exists).

## Blocking findings

### P1-1: Reattaching within 30 s of a closed terminal leaves the block unable to take typing, with no message and no end

- **Files:** `crates/apps/rusty_mux/crates/server/src/state.rs:238-242` makes it reachable. The client side is `crates/apps/rusty_mux/crates/tui/src/main.rs:985-991`, `:1397` and `:1598`.
- **Trigger:** `rusty-mux` dies without detaching, and the person reattaches within 30 s. This is the ordinary "closed the terminal window" case: the TUI has no signal handling, so SIGHUP kills it. Local sockets are affected too, because `CONTROL` and `PANE` always ask for `TAKEOVER` (`main.rs:82-89`).
- **Trace (source-traced; socket tests cannot run here):**
  1. `rusty-mux SOCK B` is running, and its focused pane holds B's lease.
  2. The terminal window closes. The process dies on SIGHUP, so it never sends the new Detach.
  3. The server sees end-of-stream on the pane's connection. Because the client has a token, `disconnect` orphans it, and it keeps the lease (`state.rs:238`).
  4. Within 30 s the person runs `rusty-mux SOCK B` again. `lease()` sends `AcquireLease`, and the server refuses with `LeaseHeld`. `Pane::take` then sets `asking = None, leased = false` (`main.rs:985-991`).
  5. At 30 s the orphan expires, and `unattach` emits `LeaseChanged{holder: None}`. Both of the new client's connections receive it, and both ignore it: `Pane::take` falls through to `_ => {}`, and `on_event` handles only layout, window-close and block-close events.
  6. The person types. `Action::Input` filters on `p.leased` (`main.rs:1397`), so every key is dropped, with no bell. Nothing asks for the lease again until a terminal resize, a focus move, a split or a layout change, which are the only callers of `sync()` and `lease()`. In a single-block window there is no focus to move.
- **Who is hurt:** the person at the terminal. Their own session will not take their typing, and the 30 s limit stated in the change fragment's known limitations understates it.
- **At base:** the connection ending dropped the client and freed the lease at once (DECISIONS row 37: "its lease is free"), so this did not happen.
- **Required correction:** when `LeaseChanged{block, holder: None}` arrives for the focused block, the TUI should ask for the lease again (call `lease()`). Separately, it is worth considering not asking for `TAKEOVER` when there is no `rejoin`: a local client can never reconnect, so the grace only costs it.
- **Regression test:** a TUI lifecycle test. Start `rusty-mux` on a block, SIGKILL it, start a second one on the same block, let the grace pass (shorten it for tests, or run the full 30 s), type `echo x`, and expect the echo. The test goes red without the fix.

### P2-1: The `Tokens` comment claims something the code does not ensure (executed)

- **File:** `crates/apps/rusty_mux/crates/server/src/state.rs:954-955`. The comment says "A takeover whose Welcome never arrived leaves the client holding only `confirmed`." In fact the client holds the token from the last Welcome it *received*. That token is `confirmed` only if the client then sent a request. On takeover, `confirmed` is copied from the old entry (`:159-161`), not set to the token the client just presented.
- **Executed probe** (`probe_token_chain`, in a scratch copy, state level):
  1. The client is confirmed with token t1.
  2. A takeover with t1 gets a Welcome with t2, which arrives. The client sends no request, like a resumed pane nobody types in.
  3. A takeover with t2 gets a Welcome with t3, which is lost.
  4. A retry with t2 gets a **new client**, so the session continues no more.
  5. A takeover with t1, presented two takeovers earlier, **still continues the client**.
- **Reach:** the TUI is not stranded by step 4 today, because every post-Welcome failure in `take_over` is final (`Missed::Broken`). Step 5 does happen for the TUI: a resumed pane that never sends a request keeps its pre-first-reconnect token valid.
- **Required correction:** make the comment state the real condition, or adopt the alternative under design question 1, which makes the comment true.
- **Regression test:** the probe above, as a unit test in `state.rs`.

### P2-2: Docs and comments the PR makes false

- **`tui/src/main.rs:505-507`.** The comment says "Detached, a server drops each block's client at once". `disconnect` orphans every client that has a token, attached or not. My executed probe `probe_detached_pane_lingers` (Detach, then close) printed `orphaned: true, still in mux (list): true`.
  - The DECISIONS row 41 wording "leaves at once" is false for the same reason.
  - The fragment's known limitation "An idle control client lingers in `list`" leaves out that every block client also lingers for 30 s, with `client-disconnected` delayed 30 s. An agent running `list` or `wait --event client-disconnected` sees that.
- **`docs/projects/mux/DECISIONS.md:37`** still says "A wrong, stale … token gets a new client … A client whose old connection already closed is gone, and its lease is free". The row was not amended or marked superseded. Row 39 ("if the server has let a client go meanwhile (its connections closed first …)") and the C33 rows (`DECISIONS.md:27` and `CAPABILITIES.md:58`, "a client entry per connection") likewise no longer match.
- **Required correction:** fix the comment and the fragment, and amend or supersede rows 37 and 39 and the C33 wording.

### P2-3: Changed behaviour with no test that goes red without it

- **TUI Detach on clean exit (`main.rs:508-512`).** No test covers it. `a_client_that_detached_before_leaving_holds_no_lease` drives the server directly and, by source trace, passes at base too, so it guards nothing in this PR.
  - Needed: a TUI lifecycle test that exits `rusty-mux` with Ctrl-] d, then acquires the lease from ctl at once and expects exit 0.
- **`Disconnect` of an orphan (`state.rs:524`).** No test. Without the change, `disconnect-client` on a client shown in `list` would exit 3 (target missing), and the fragment's "another client can still end it with `Disconnect`" would be false.
  - Needed: a test in `server/tests/labels.rs` that orphans a `TAKEOVER` client, disconnects it, and expects `Done` and the lease to be free.
- **Tests that do go red at base (source-traced):** `an_orphan_expires_only_by_its_own_connection` (does not compile at base) and `a_takeover_whose_welcome_was_lost_can_be_retried_with_the_old_token` (red under either accept order).
  - `a_client_whose_connection_ends_is_kept_for_a_reconnect` is red at base only if the old connection's end-of-stream is handled before the new Hello. That is the likely order, but it is a scheduling order, not a waited-for marker.

## Design questions (for the owner)

1. **Confirmation keyed on requests.** Row 41 (claimed owner-chosen, "to be confirmed on the PR") confirms a token only by a later request. That leaves a used token valid indefinitely for a pane that never sends a request (P2-1, step 5), which goes against row 37's "a used token is worthless". It also strands a protocol client that got a Welcome but had not sent a request yet.
   - Alternative: on a takeover, record the *presented* token as `confirmed`. Presenting it proves the client holds it. That retires older tokens at every takeover, and a lost Welcome can always be retried.
2. **Grace versus retry schedule.** The server grace is a fixed 30 s, but the client keeps retrying after 2, 4, 8, 16, then every 30 s. Take a half-done takeover whose connection then ends, followed by an outage longer than about 30 s: the client comes back to "the server let this client go".
3. **Agents during the grace.** For up to 30 s after a person's terminal dies, an agent's `acquire-lease` is refused by a client that no longer exists. This is documented, and agents can `wait --event lease-changed`, but `SKILL.md` ("a user typing in that block holds it") does not mention it.

## Optional improvements

- `state.rs:422` (pre-existing, not in this diff): `"not a client request: {other:?}"` would format a second `Hello` with its takeover token into a `Failed` reply. It only goes back to the sender, but it is worth redacting.

## Failure classes (step 2)

- **Lost handshake:** see P2-1 and design question 1. The control-connection case the PR targets, `a_trickling_answer_is_given_up_in_time`, traces correctly: the given-up connection is orphaned and resumed with the confirmed token.
- **Stale connection:** ruled out. `served_by` gates requests, and `expire` checks `Rc::ptr_eq`. I traced takeover→orphan→takeover→orphan with the old timer firing.
- **Split stream, deadlines, last output, silent truncation, outside config:** not touched by the diff. The handshake deadline (`answer`) is unchanged.
- **Secrets:** tokens are not logged on any new path. No new files.
- **Timing in tests:** the moved marker in `a_split_window_stays_on_screen_while_the_path_is_down` is sound: the client is idle during the backoff, and `rejoined` forces a full redraw. No new `Notify` waits. One scheduling-order dependency is noted in P2-3.
- **Agent contract:** no catalog change. Exit codes are unchanged, and `disconnect-client` on an orphan returns 0, not 3. Lease release can be waited on via `lease-changed`.

## Checks and validation gaps

**Checks run** (target directory outside the tree):
- **`cargo test -p rusty_mux_server`:** 50/51 unit tests pass, including the new `an_orphan_expires_only_by_its_own_connection`. Every integration test fails with `bind: Operation not permitted`, including all of `takeover.rs` and `a_client_of_another_user_is_refused`. A Python `AF_UNIX` bind probe confirms the sandbox blocks all Unix-socket binds.
- **`cargo test -p rusty_mux_tui`:** 30/31 unit tests pass. The failure is `real_ssh_reads_one_owned_forward_of_the_exact_paths`, which needs real `ssh`. All 22 `lifecycle.rs` tests fail on socket bind.
- **`cargo test -p rusty_mux_ctl`:** 63/64 unit tests and 2/2 `agent.rs` tests pass. The rest fail on socket bind: one unit test and 30 of 34 `ctl.rs` tests.
- **`cargo clippy -p rusty_mux_server -p rusty_mux_tui -p rusty_mux_ctl --all-targets -D warnings`:** clean.
- **`python3 .github/scripts/changes.py check`:** "541 fragment(s) ok".
- **Probes I ran:** `probe_token_chain` and `probe_detached_pane_lingers`, both at state level in a scratch copy, with the results quoted above.

**Validation gaps:**
- I could not run the new and changed `takeover.rs` tests or the two changed lifecycle tests, at head or at base, so their red-at-base status is source-traced only. To settle it, run `cargo test -p rusty_mux_server --test takeover` and `cargo test -p rusty_mux_tui --test lifecycle` at both SHAs where Unix-socket bind is allowed.
- P1-1 is source-traced. The TUI test described under P1-1 would settle it.
- I could not check real-sshd behaviour (when sshd closes the forwarded channel after a client dies) or Windows.
- The owner confirmation claimed in DECISIONS row 41 ("decision cards… to be confirmed on the PR") is PR text. I could not verify it.
