# Review of Rusty-Mill/rusty_mill PR #1251: changes required

The fix is incomplete. A second lost handshake, after a takeover on which the client sent no request, still drops the client. I proved this with a probe I ran. I couldn't run any test that opens a socket, because the sandbox blocks socket creation.

- **Base:** `d05170b8cc082cffaf6c348411e82bea84b9632d`
- **Head reviewed:** `55d4bbf92e2d5f8f1b12aa0ffeddf57775fe0375`. `git fetch origin pull/1251/head` gave the same SHA. It is one commit on top of the base.

## Invariants for what the diff touches

| Item | Invariant | Prior art |
|---|---|---|
| Hello/Welcome takeover token | The client can always present a token the server accepts, whichever Welcome was lost (lost-handshake class, #1243/#1251). A used token stops working once the client provably holds a newer one (DECISIONS row 37, as revised by row 41). | mosh keeps the session key fixed and lets the newest authenticated datagram roam, so no state is rotated in a message that can be lost. |
| Orphan state: `disconnect`, `expire`, `orphans` | Only the connection that ended can expire the client (generation check). A takeover inside the grace cancels the expiry. The lease stays with the orphan for at most 30 s (row 41). | mosh's server holds the session until its timeout. tmux control mode has no takeover: a client that ends is gone. |
| `request()` confirmation | Only the connection now serving the client can confirm its token. | — |
| Clean exit: TUI `Detach` | After a clean exit, the person's block clients hold no lease (row 41, fragment). | — |
| `disconnect-client`, `list`, `client-disconnected` event | `disconnect-client` can end an orphan (C33, row 28). `list` and events report clients truthfully. | — |

The diff adds or changes no catalog method or feature bit. ctl and MCP never ask for `TAKEOVER` (`grep` finds it only in `tui/src/main.rs:86,89`).

## Blocking findings

### 1. P1: a second roam with a lost Welcome still drops the client
*Executed.* `server/src/state.rs:159-161`

**Trigger:** a takeover on which the client sends no request, followed by a takeover whose Welcome is lost.

**Cause:** after a successful takeover, `confirmed` is copied from the old entry (`self.tokens.get(&c)…t.confirmed`). It should be set to the token the client just presented. Presenting a token proves the client holds it.

A resumed pane sends no request: `tui/src/main.rs:1681` attaches only when `resumed.is_none()`, and `sync()` sends a resize only if the size changed. So an idle or unfocused pane never confirms its new token.

**Trace, with a probe added to `state.rs`'s regression module in a scratch copy:**
1. The pane connects and gets `T0`. Its `Attach` confirms `T0`, and the path dies.
2. Roam 1: the takeover with `T0` succeeds. The server stores `{current: T1, confirmed: T0}`, the client gets `T1`, and the pane stays idle. The path dies again (for example the laptop sleeps twice).
3. Roam 2: the takeover with `T1` succeeds. The server stores `{current: T2, confirmed: T0}`, but the Welcome is lost or the handshake gives up.
4. The retry presents `T1`, the only token the client has. It gets a **new** client:
   `assertion left == right failed: the retry with t1 should continue the client`.

**Who is hurt:** the person at the terminal. `reach()` returns `Missed::Dropped` and `rusty-mux` exits with "the server let this client go". The orphan then keeps its lease for 30 s. This is exactly the failure the PR says it fixes, one roam later.

**Fix:** `let confirmed = continued.and(takeover).map(|t| t.token);`. With that change in scratch, the probe passed and the other 50 unit tests still passed (the one failure is the sandbox test below).

**Regression test:** the probe as written. Connect, send a request, disconnect. Take over with `T0` and disconnect without a request. Take over with `T1` and disconnect. Take over with `T1` again and assert the same `ClientId`. It goes red at the head, and also as a `server/tests/takeover.rs` test.

### 2. P2: a clean exit over `--ssh` can lose the `Detach`, so the lease is held for 30 s
*Source-traced.* `tui/src/main.rs:505-518`, `tui/src/ssh.rs:161-166`

**Trigger:** `--ssh` only. Ctrl-] d, then an immediate reattach.

**Trace:**
1. Each pane writes `Detach` into the local forward socket.
2. Straight after that, `shutdown(Both)`, `drop(app)` and `drop(kept)` run, and `Forward::drop` SIGKILLs `ssh`. Nothing waits for `ssh` to read and forward those bytes.
3. `Detach` can be lost in either of two ways:
   - `ssh` is killed before it reads the bytes from the socket.
   - Its TCP socket closes with unread incoming block output, which makes the kernel send an RST and discard unsent data.
4. The server then sees only the channel close, orphans the pane client and keeps its lease for 30 s.

**Who is hurt:** a person or agent who reattaches is refused the lease (`LeaseHeld`) for up to 30 s. This contradicts the PR's own row 41 ("leaves at once without its lease") and the fragment's **Changed** line. The code comment "Shutting the socket below still delivers this first" holds only for a direct local socket.

**Fix:** wait (bounded, about 1 s) for each `Detach`'s `Done` before stopping the forward.

**Regression test:** a TUI lifecycle test with `relaying_ssh`. Ctrl-] d, then a second client's `AcquireLease` on the block succeeds at once.

### 3. P2: docs and comments disagree with the code
- **DECISIONS row 37** still says "A client whose old connection already closed is gone, and its lease is free" and "rotating the token on each Welcome makes a used token worthless". **Row 39** still says "if the server has let a client go meanwhile (its connections closed first…)" and "A local socket keeps today's behaviour". Neither row is marked superseded (compare row 6). These are Claude-default rows, so the code may change them, but the rows must be updated.
- **`proto/src/message.rs:127-128`** says `Takeover.token` is "the token the server last gave that client in its Welcome". A confirmed older token is now accepted too.
- **`tui/src/main.rs:505`** says "Detached, a server drops each block's client at once". This is false: `disconnect()` (`state.rs:238`) orphans any client that holds a token, attached or not. Row 41's "so it leaves at once" is false for the same reason: `list` iterates `mux.clients()`, so detached pane clients stay listed for 30 s too. The fragment mentions only "An idle control client lingers".
- **`client-disconnected` events** (`ctl/src/render.rs:245`, `script/src/lib.rs:133`; usable with `wait --event` and `on` rules) now arrive 30 s after any `rusty-mux` client leaves, even after a clean exit. Neither the fragment, the decision row nor `SKILL.md` says so.

**Fix:** update rows 37 and 39, the proto doc comment, the TUI comment, the fragment and row 41, and document the event delay.

### 4. P2: missing or non-guarding tests
- **The TUI's `Detach` before exit** has no test that goes red without it. `server/tests/takeover.rs::a_client_that_detached_before_leaving_holds_no_lease` should pass at the base too: there, `Detach` already released the lease and closing the connection dropped the client. So it does not guard the new behaviour. This is source-traced; I couldn't run it. It belongs in a TUI lifecycle test: a clean detach, then another client takes the lease at once.
- **The real expiry** (`conn.rs:47-51`, sleep then `expire`) is not tested through `conn::run`. The unit test calls `expire` directly, so removing the sleep-and-expire wiring would leave every test green. It needs a server test with an injectable grace or paused time.
- **`a_client_whose_connection_ends_is_kept_for_a_reconnect`** may pass at the base by timing alone, if the takeover's Hello is handled before the old connection's end of stream. It should wait for a marker. I couldn't run it at either SHA.

The other new tests are red at the base:
- `a_takeover_whose_welcome_was_lost_can_be_retried_with_the_old_token` fails there because the old token no longer matches. Source-traced.
- `an_orphan_expires_only_by_its_own_connection` does not compile there, because `disconnect` returns `()` and `expire` does not exist.

## Failure classes checked
- **Lost handshake:** finding 1.
- **Stale connection:** ruled out. `served_by` gates requests and confirmation, and `expire` uses `Rc::ptr_eq` against the cancel of the connection that ended. A takeover clears `orphans`, and `disconnect-client` on an orphan is final.
- **Split stream and deadlines:** the diff does not touch them.
- **Last output:** the moved mark in `a_split_window_stays_on_screen_while_the_path_is_down` is sound. `sync()` returns early while the path is lost (`main.rs:1550`), so no redraw can land before the third login.
- **Silent truncation and outside config:** the diff does not touch them.
- **Secrets:** tokens are not logged, the comparison stays constant-time (`|` does not short-circuit), and the PR writes no new files.
- **Timing in tests:** see finding 4.

## Design questions for the owner
1. **Should local clients get the grace?** The TUI asks for `TAKEOVER` on local sockets too, but has no way to rejoin locally (`rejoins` needs a `Rejoin`). So for a local `rusty-mux` that is killed or whose terminal closes, the grace only costs a 30 s lease lock and gains nothing. Should the grace apply only to `--ssh`, or should local clients not ask for `TAKEOVER`?
2. **Should a clean exit leave at once?** Should a client be able to say it is leaving, so a clean exit drops it immediately? That would fix the `list` and `client-disconnected` lag for agents.
3. **Confirm row 41's source.** It cites owner decision cards from 2026-10-30, "to be confirmed on the PR". Nothing in the repo can verify this; the owner should confirm it.

## Optional
- `confirmed` stays valid for as long as the new connection sends no request. That is fine under the same-user socket model, but worth a sentence in row 41 for the future shared mode.

## Checks
| Check | Result |
|---|---|
| `cargo test -p rusty_mux_server` | Unit tests: 50 passed, 1 failed (`a_client_of_another_user_is_refused`, `bind` refused by the sandbox). Every integration test failed at `bind` (EPERM). |
| `cargo test -p rusty_mux_tui` | Unit tests: 30 passed, 1 failed (`real_ssh_reads_one_owned_forward_of_the_exact_paths`, also fails at the base, see below). All 22 lifecycle tests failed on the sandbox's socket block. |
| `cargo test -p rusty_mux_ctl` | Unit tests: 63 passed, 1 failed (socket). `agent`: 2 passed. `ctl`: 4 passed, 30 failed (socket). |
| `cargo clippy -p server -p tui -p ctl --all-targets -D warnings` | Clean. |
| `python3 .github/scripts/changes.py check` | 541 fragments ok. |
| Probe (finding 1) | Red at the head, green with the proposed fix. |

**Validation gaps:**
- **No socket tests ran.** The sandbox refuses AF_UNIX `socket()` with EPERM, so no socket-based server, TUI or ctl test ran at either SHA. That includes every new `takeover.rs` test and the two lifecycle tests the PR says it fixes. To change that, someone would have to allow unix sockets in the sandbox settings; that's your call, and I didn't touch them. Until they run, these are unverified:
  - whether the head's CI is green;
  - whether `a_trickling_answer_is_given_up_in_time` is still flaky;
  - whether the new tests go red at the base.
- **Not run:** real sshd, so finding 2 is source-traced only.
- **Not run:** Windows.

**Outside this PR:** `ssh.rs::real_ssh_reads_one_owned_forward_of_the_exact_paths` fails at the base too, with OpenSSH 10.2p1 ("Bad local forwarding specification"). The `-L` escaping from #1236 may be rejected by current OpenSSH, which would break `--ssh` for paths with those characters. It needs its own issue.

**Verdict: changes required.**