I've finished reviewing PR 1251. Verdict: **changes required**. I found two P1 and three P2 defects. Most of the integration tests could not run, because the sandbox blocks Unix sockets (details under Checks).

# Review: Rusty-Mill/rusty_mill PR #1251 ("rusty_mux: keep a reconnecting client through a lost handshake")

- **Base:** `d05170b8cc082cffaf6c348411e82bea84b9632d`
- **Head reviewed:** `55d4bbf92e2d5f8f1b12aa0ffeddf57775fe0375`. `git fetch origin pull/1251/head` returned this SHA, which is also the checkout's HEAD. The base is the merge-base, and the range is one commit.
- **Touched:** `server/src/{conn,state}.rs`, `server/tests/takeover.rs`, `tui/src/main.rs`, `tui/tests/lifecycle.rs`, DECISIONS row 2026-10-30, and the change fragment `changes/2026-10-30-mux-reconnect-grace.md`. No catalog methods or events change.

## Step 1: invariants for what the diff touches

| Item | Invariant | Prior art |
|---|---|---|
| Welcome token / `Tokens {current, confirmed}` | Lost handshake: whatever token the client last *received* is still accepted, so a lost Welcome never strands it. A token that was replayed and then superseded stops working. | mosh does not rotate a secret per reconnect: the session key is fixed and roaming is implicit, so it has no lost-rotation problem. |
| Orphan grace (`disconnect` → sleep → `expire`) | Only the ending connection's own expiry drops the client. A takeover within the grace keeps the id, attachment and lease. The client's retry schedule fits inside the grace. | mosh keeps server state with no timeout. tmux drops a control client when its connection ends. |
| `disconnect_other` / `list` | DECISIONS C33: any client may end any other, and the lease is freed. CAPABILITIES C33 says `list` shows one client per connection. | tmux `detach-client` |
| TUI clean exit (`Detach` per pane) | Detaching frees the lease at once. This is the PR's own claim. | tmux `detach-client` |
| Lifecycle test edit | It waits for a marker, not a sleep. | — |

## Blocking findings

### 1. P1: after an outage of about 30 s, a reconnect that gives up mid-handshake can never resume. The PR's headline fix fails in exactly the long-outage case.
**Files:** `tui/src/main.rs:1256-1262` (backoff), `:96` (`BACKOFF` = 30 s), `:328` (`RELOGIN` = 10 s); `server/src/state.rs:46` (`ORPHAN_GRACE` = 30 s); `server/src/conn.rs:47-51`.

**Trace (source-traced):**
1. The path is cut. Four logins fail, and `tries` reaches 4 after waits of 2, 4, 8 and 16 s.
2. Attempt 5 logs in, and the server takes the control client over (current token T1, confirmed T0).
3. The Welcome trickles in and the TUI gives up after `HANDSHAKE` (10 s). `discard()` sends SIGKILL to that ssh, and the server's 30 s grace starts.
4. `retry()` sets `tries = 5`, so the next wait is `min(1<<5, 30)` = **30 s**. The next Hello arrives at 30 s plus the ssh spawn and login, which is after `expire()` has already dropped the client.
5. `takes_over` finds no tokens, and the TUI exits with "the server let this client go while the path was down".

A give-up at an earlier attempt loses the same way if it is followed by one or two 10 s `RELOGIN` timeouts.

**Who is hurt:** the person at the terminal loses the attached session, with the 30 s lease hold and the exit this PR set out to remove.

**Correction:** after a `Retry` whose attempt got past Hello (the server may hold an orphan), retry well inside `ORPHAN_GRACE`. Alternatively, derive the grace from the client's worst gap, which is `BACKOFF + RELOGIN + HANDSHAKE`, and document the bound.

**Regression test:** `probe_a_late_give_up_mid_handshake_still_resumes` in the scratch copy (`$TMPDIR/r1251/head/.../tui/tests/lifecycle.rs`, compiled but not run). It uses the stand-in ssh plan `relay, fail×4, trickle 0, relay`, then `type_until("two-2")`. By the trace above it fails at head.

### 2. P1: over `--ssh`, the new `Detach` sent before exit races a SIGKILL of the forward, so a cleanly detached client can keep its lease for 30 s.
**Files:** `tui/src/main.rs:505-518`, `tui/src/ssh.rs:161-166`.

**Trace (source-traced):**
1. The person presses Ctrl-] d. `pane.send(Detach)` writes into the local forward socket, `shutdown(Both)` follows, then `drop(app)` drops the Rejoiner, which drops `SshPath` and so `Forward::drop`, and `child.kill()` sends SIGKILL to ssh.
2. Nothing orders ssh reading, encrypting and sending those bytes before the kill. If ssh's TCP receive queue still holds unread data (block output streaming), Linux resets the connection and throws away the unsent data.
3. The server sees the connection end without a `Detach`, so the client is orphaned at `state.rs:238-241` with its lease held for 30 s.

**Who is hurt:** a second client, or an agent running `acquire-lease`, `input` or `send-keys`, is refused with `LeaseHeld` for 30 s after a deliberate detach. Before this PR the lease was freed as soon as sshd closed the channel. The fragment claims the opposite ("release their leases at once").

**Correction:** before stopping the forward, wait (bounded) for each pane's `Done` to its `Detach`, or close ssh gracefully instead of with SIGKILL.

**Regression test:** a lifecycle test with `relaying_ssh`. Detach, then a ctl `acquire-lease` on the block must succeed immediately. The stand-in is also killed with SIGKILL, so it shows the race.

### 3. P2: a takeover carries the old `confirmed` token forward instead of recording the token it was just shown. A client holding a token it received can then be refused.
**Files:** `server/src/state.rs:159-163`. The `Tokens` doc at `:952-957` ("leaves the client holding only `confirmed`") is false in this trace.

**Trace (executed):** probe `probe_second_lost_welcome_after_unconfirmed_takeover` in the scratch `state.rs`.
1. The client connects and gets T0. A request confirms T0.
2. Takeover with T0: the Welcome with T1 arrives and no request follows.
3. Takeover with T1: the Welcome with T2 is lost. Server state is now `{current: T2, confirmed: Some(T0)}`.
4. A retry with T1 starts a **new client**: "retry with the token the client holds was refused".

The shipped TUI doesn't hit this today. Its control connection always sends `List` after a takeover Welcome, and a pane failure ends the client rather than retrying. Any other client of the protocol does hit it.

**Correction:** set `confirmed = continued.and(takeover.map(|t| t.token))`, since the token presented in the Hello is proof the client holds it. With that change in scratch the probe passes and the other unit tests stay green.

**Regression test:** that probe.

### 4. P2: docs and comments disagree with the code.
- **`main.rs:505`** says "Detached, a server drops each block's client at once". In fact any `TAKEOVER` client is orphaned whether or not it is attached (`state.rs:238`). So every block client lingers in `list` for 30 s.
  - DECISIONS row 41 says it "leaves at once".
  - The fragment says only "an idle control client lingers".
- **DECISIONS row 37 (step 2a) is not superseded.** It still says "A client whose old connection already closed is gone, and its lease is free" and "rotating the token on each Welcome makes a used token worthless".
- **DECISIONS row 39 (step 2c) is not superseded.** It still says "A local socket keeps today's behaviour". In fact `CONTROL` and `PANE` (`main.rs:82-89`) negotiate `TAKEOVER` locally too, so a killed local TUI now holds its lease for 30 s even though no reconnect is possible there.
- **`proto/src/message.rs:127-128` and `:328-329`** describe a single token, "the token the server last gave", and "Each Welcome replaces it".
- **CAPABILITIES C33** says `list` has "a client entry per connection", but orphans have no connection and are still listed.
- **`takeover.rs:89`** still asserts "a token works once", but the test now has to send a request first to make that true.

**Correction:** strike through or amend rows 37 and 39, fix the comment and the proto docs, and update the fragment and C33.

### 5. P2: changed behaviour with no test that fails without it.
- **(a) Grace expiry** (`conn.rs:47-51`): deleting the `sleep` and `expire` leaves orphans for ever, and no test fails. The unit test calls `expire` directly. A server test under `server/tests/` needs an injectable grace (for example a `Config` field) and should assert that `lease-changed` and `client-disconnected` fire after it.
- **(b) TUI detach on exit:** nothing covers it. `a_client_that_detached_before_leaving_holds_no_lease` passes at base by trace, because at base closing the connection frees the lease anyway. A TUI test belongs with the stand-in ssh, as in finding 2.
- **(c) `a_trickling_answer_is_given_up_in_time`:** it detaches right after the third login and never asserts that the retry resumed the client. A `type_until` after the third login would prove the screen and lease came back, and would fail at base every time instead of about half the time.

## Design questions (documented behaviour that hurts)
- **Local TUI:** a killed or closed local TUI holds its lease for 30 s although it can never reconnect (it has no rejoiner). This is in the fragment's limitations. Should the TUI request `TAKEOVER` only with `--ssh`?
- **Agents:** a vanished TUI now appears in `list` as a lease holder for 30 s, and `client-disconnected` and `lease-changed` arrive 30 s late. `SKILL.md` doesn't tell agents that `disconnect-client` frees such a lease.
- **Owner confirmation:** DECISIONS row 41 says "Owner chose … to be confirmed on the PR". There is no confirmation in the repo, so I couldn't verify it.

## Optional improvements
- `without_the_feature_a_client_goes_with_its_connection` polls `list` every 20 ms; it could wait on `client-disconnected` instead.
- The exit-path `Detach` is a blocking write with no deadline, the same as the existing input writes. A stalled forward with a full buffer could hang Ctrl-] d.
- `a_client_whose_connection_ends_is_kept_for_a_reconnect` could pass at base if the takeover is handled before the server reads the old connection's EOF. The unit test covers the deterministic case.

## Failure classes
- **Lost handshake:** findings 1 and 3.
- **Stale connection:** ruled out. `expire` matches by `Rc::ptr_eq`, and the orphans map holds the `Rc`, so the pointer can't be reused. Stale requests are filtered by `served_by` before they can confirm a token.
- **Split stream, last output, silent truncation, outside config:** the diff touches no filter, close path, reply limit or ssh arguments.
- **Deadlines:** the TUI deadlines are unchanged; see the optional note on the blocking write.
- **Secrets:** no token is logged (`Tokens: Debug` is never printed) and no new files are written.
- **Timing in tests:** see finding 5(c) and the optional notes. No new wait relies on `Notify`.

## Checks
| Check | Result |
|---|---|
| `python3 .github/scripts/changes.py check` | passed: 541 fragments ok |
| `cargo clippy -p rusty_mux_server -p rusty_mux_tui -p rusty_mux_ctl --all-targets -D warnings` (clean head copy) | passed |
| `cargo test -p rusty_mux_server --no-fail-fast` | lib: 50 passed, including the new orphan unit test. 1 failed (`a_client_of_another_user_is_refused`) on a sandbox EPERM from `bind`; base fails it the same way. All of `server/tests/*`, including the 4 new takeover tests, failed **only because the sandbox forbids AF_UNIX sockets** (`socket()` returns EPERM, checked directly). Not run. |
| `cargo test -p rusty_mux_tui --no-fail-fast` | lib: 30 passed. 1 failed (`real_ssh_reads_one_owned_forward…`) because the local ssh rejects the forward spec, which this PR doesn't touch. All 22 `lifecycle.rs` tests: no sockets, not run. |
| `cargo test -p rusty_mux_ctl --no-fail-fast` | lib: 63 passed. 1 failed, and 30 of the 34 `ctl.rs` tests failed: no sockets, not run. |
| Probes in scratch (`$TMPDIR/r1251/head`) | State probe for finding 3: executed, fails at head and passes with the proposed fix. Lifecycle probe for finding 1: compiled only. |

**Validation gaps:**
- Every socket-based test (server, TUI, ctl integration), at head and base, needs a run outside this sandbox. That needs permission for Unix sockets, which only you or an administrator can change.
- Finding 2 needs a run against real OpenSSH and sshd.
- Windows was not run.

## Verdict
**changes required**