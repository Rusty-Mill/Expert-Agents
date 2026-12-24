<!-- mux/1251-r1 run 5, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 514 s, 1552913 tokens, $1.28 -->

# Review of Rusty-Mill/rusty_mill PR 1251: changes required

The PR fixes the case where a reconnect gives up mid-handshake, but only once. If an idle pane is taken over a second time and that Welcome is lost, the client is still dropped. I confirmed this with a probe test, and the same probe passes once a one-line fix is applied.

- **Repository / PR:** Rusty-Mill/rusty_mill #1251
- **Base:** `d05170b8cc082cffaf6c348411e82bea84b9632d`
- **Head reviewed:** `55d4bbf92e2d5f8f1b12aa0ffeddf57775fe0375`. `git fetch origin pull/1251/head` gives the same SHA. It is one commit: "rusty_mux: keep a reconnecting client through a lost handshake".

## What the diff touches, and the rule each must follow

| Item | Rule it must keep | Holds? |
|---|---|---|
| `Hello{takeover}` → `Welcome{token}` (`State::connect`, `takes_over`) | If a Welcome is lost, the client still holds a token the server accepts, and keeps its lease (#1243 failure class; new DECISIONS row 2026-10-30) | **No.** See finding 1. |
| `State::request` confirming the token | Only the connection that currently serves the client can confirm it | Yes. `serve` checks `served_by` before `request` (`conn.rs:62`), so a replaced connection's queued request is ignored. |
| Orphan lifecycle (`disconnect` → `orphans` → `expire`) | Only the ending connection's own grace drops the client; a takeover in the meantime cancels the expiry | Yes. `expire` compares the cancel with `Rc::ptr_eq`, and `connect` removes the orphan entry. The new unit test covers this. |
| `Disconnect` aimed at an orphan | C33: any client may end another, which frees its lease | Yes (`state.rs`, `clients ∥ orphans`). The sleeping task's later `expire` then does nothing. |
| `list` and `client-disconnected` | C33: `list` has "a client entry per connection" | Changed: orphans are listed, and their `client-disconnected` comes up to 30 s late. Partly documented; see finding 2. |
| TUI `Detach` before a clean exit | Releases leases at once | Yes for leases. `Pane::send` writes synchronously before `hang_up`, and `unattach` drops the lease. |

**Prior art.** mosh keeps one fixed session key, so it has nothing to rotate and nothing to lose in a handshake. Its server keeps the session until a timeout. The usual safe pattern for a rotating token is to keep the token the peer *proved* it holds until the peer acknowledges the new one. This PR keeps the last token confirmed by a request instead, and that is the gap.

## Blocking findings

### 1. P1: an idle pane is dropped when a second takeover's Welcome is lost

- **Where:** `crates/apps/rusty_mux/crates/server/src/state.rs:159-161`. The doc comment at `state.rs:952-957` claims the opposite.
- **Trigger:** two path losses in a row, with no request sent on a pane between them, and the second handshake given up. This is the exact case `a_trickling_answer_is_given_up_in_time` exercises.
- **Why:** `confirmed` is copied from the previous `Tokens`, not set to the token the takeover just presented. A resumed pane never sends a request after its Welcome:
  - `tui/src/main.rs:1681-1683` sends `Attach` only when `resumed.is_none()`.
  - Input goes only to the focused pane.
  - Only the control connection sends `Sync`.
- **Trace (executed as a unit probe on `State`; source-traced through `reach`):**
  1. A pane connects and gets Welcome T0. It sends `Attach`, so confirmed = T0.
  2. The path is lost. A takeover with T0 succeeds: current T1, confirmed T0. The pane gets the Welcome and stays idle, as a non-focused split does.
  3. The path is lost again. A takeover with T1 succeeds on the server: current T2, confirmed T0. That Welcome is lost and the client gives up.
  4. The client retries with T1, the only token it holds. It matches neither current (T2) nor confirmed (T0), so `takes_over` returns `None` and a new client is created.
  5. `reach` returns `Missed::Dropped` and `rusty-mux` quits with "the server let this client go".
- **Who is hurt:** the person at the terminal. The session ends, and the old client keeps its lease for 30 s.
- **Probe result:** `assertion left == right failed: resumed with T1, the token the client holds`.
- **Required correction:** on a takeover, keep the token that was presented (the one the client proved it holds) as the accepted fallback until a request arrives on the new connection. For example: `let confirmed = continued.and(takeover).map(|t| t.token);`. With that change in a scratch copy, the probe passes and the other 51 server lib tests are unaffected; the only failure is the socket test the sandbox blocks.
- **Regression test:** add a `server/tests/takeover.rs` test that does: take over with T0 → wait ready → send no request → take over with T1 → drop both → retry with T1 → same id, and typing still works. The probe is `probe_idle_pane_second_lost_welcome`; it is red at head and green with the fix.

### 2. P2: the docs say a clean exit leaves at once, but block clients linger for 30 s

- **Where:**
  - `tui/src/main.rs:505-507` says "Detached, a server drops each block's client at once".
  - The DECISIONS.md row 2026-10-30 says "so it leaves at once".
  - The change fragment's Known limitations mention only "an idle control client lingers".
- **Why:** `PANE` includes `TAKEOVER` (`main.rs:89`), and `disconnect` orphans every client that holds a token, attached or not (`state.rs:239-243`). A `Detach` only gives up the attachment and lease.
- **Trace (source-traced):**
  1. The user quits cleanly. Each pane sends `Detach`, then the socket is shut.
  2. The server releases the lease, then orphans each pane client.
  3. For 30 s, `rusty-mux-ctl list` shows N+1 clients from the departed TUI, and `client-disconnected` for each arrives about 30 s late.
- **Who is hurt:** an agent using `list` or waiting on `client-disconnected` to see that a person has left.
- **Also not documented:**
  - Ctrl-] d while the path is down (`app.lost.is_some()`) sends no Detach, so leases are held for 30 s. The fragment lists only "killed, or its terminal closed".
  - CAPABILITIES C33 still says "one client entry per connection".
- **Required correction:** either make the docs, the code comment and the fragment match the code (every block client lingers, and so does a detach made while the path is down), or have the server drop a `TAKEOVER` client right away when it ends detached and holds no lease. The second option must not apply to the control client, which is never attached and still needs the grace.
- **Regression test** (if the behaviour changes): a server test that sends `Detach` on a `TAKEOVER` client, drops it, then checks that `list` no longer shows it, within `PATIENCE`.

### 3. P2: the new tests do not guard the behaviour they were added for

- **No test for the TUI's Detach-on-exit** (`main.rs:508-512`).
  - `a_client_that_detached_before_leaving_holds_no_lease` (`takeover.rs:155`) also passes at base, source-traced: at base, the EOF drops the client and frees the lease anyway.
  - Nothing goes red if the TUI change is removed.
  - Needed: a `tui/tests/lifecycle.rs` test with the stand-in `ssh`. After a clean `detach(tui)`, a second client attaches and `AcquireLease` succeeds right away, well under 30 s.
- **`a_client_whose_connection_ends_is_kept_for_a_reconnect` (`takeover.rs:137-150`) depends on scheduling.**
  - It calls `drop(old)` and then immediately sends the takeover Hello. If the server handles the new connection before it reads the old one's EOF, the takeover hits a still-connected client, and the test passes at base too.
  - Whether the orphan path is exercised depends on the order the scheduler picks.
  - Needed: a deterministic `State` unit test. Call `connect` with TAKEOVER, then `disconnect`, check it returns `true`, then `connect` with the takeover and check the id is the same, the client is still attached and the lease is kept. Or wait for a server-side marker of the end.

## Failure classes checked

| Class | Result |
|---|---|
| Lost handshake | Finding 1 (executed). The single-loss case is fixed and tested (`a_takeover_whose_welcome_was_lost…`, which is red at base). |
| Stale connection | Ruled out. `serve` checks `served_by` before each request, `expire` checks cancel identity, and the orphan's cancel is replaced on takeover. |
| Split stream / deadlines | Ruled out. The diff touches no filters or framing, and `Frames` is unchanged. |
| Last output | Ruled out. While a client is orphaned its output is dropped, and the takeover sends a fresh snapshot (`connect`, `send_snapshot`). |
| Silent truncation | Not touched. |
| Outside config | Not touched; the ssh invocation is unchanged. |
| Secrets | No issue. Tokens are compared with `constant_time_eq` (a non-short-circuit `\|`), are never logged, and no files are added. The accepted token now has a wider window (it stays valid until a request), as the new decision row allows. |
| Timing in tests | Finding 3. The `lifecycle.rs` marker move is sound: `draw` renders as a diff, so nothing is written while the path is down, and marking before login 3 cannot match early. No `Notify` waits are added. |

## Agent contract

No catalog method, event or feature bit is added or changed, and exit codes are untouched. What an agent sees through `list` and `client-disconnected` changes; that is covered in finding 2.

## Design question

The 2026-10-30 DECISIONS row is labelled "Owner chose … to be confirmed on the PR". The owner should confirm on #1251 that orphans showing in `list` and holding a lease for 30 s is acceptable. If so, the 2c row's rationale ("the server end the clients") is now out of date and should be updated.

## Optional improvement

- `takes_over` keeps accepting `confirmed` even after the new Welcome has evidently been received. Accepting the old token only until the first request on the new connection, as the doc comment intends, is already the case once finding 1 is fixed.

## Checks performed

All runs were in scratch exports of head under `$TMPDIR`, not in the reviewed tree.

| Check | Result |
|---|---|
| `cargo test -p rusty_mux_server` | lib: 51 passed. The one failure, `tests::a_client_of_another_user_is_refused`, is the sandbox refusing `bind` with EPERM. The integration tests did not run. |
| `cargo test -p rusty_mux_tui` | lib: 30 passed, 1 failed (sandbox socket). The lifecycle tests did not run. |
| `cargo test -p rusty_mux_ctl` | lib: 63 passed, 1 failed (sandbox EPERM). The ctl tests did not run. |
| `cargo clippy -p rusty_mux_server -p rusty_mux_tui -p rusty_mux_ctl --all-targets -D warnings` | Clean. |
| `python3 .github/scripts/changes.py check` | "541 fragment(s) ok". |
| Probe `probe_idle_pane_second_lost_welcome` (unit test on `State`) | **Fails at head**; passes with the suggested fix. |

## Validation gaps

- **Integration tests not seen passing.** The sandbox refuses AF_UNIX `bind`, so I could not run any socket-based test: all of `server/tests/takeover.rs` (including the four new tests), `tui/tests/lifecycle.rs` and the ctl integration tests. I also could not run the new tests at base. Settle this with CI or a local run of `cargo test -p rusty_mux_server --test takeover` and `-p rusty_mux_tui --test lifecycle` at head and at base.
- **Not tested here:** real sshd and Windows behaviour.

## Verdict

**Changes required.** One P1 (finding 1) and two P2s (findings 2 and 3).
