# Review of PR 1251: keep a reconnecting client through a lost handshake

- **Repository:** Rusty-Mill/rusty_mill
- **PR:** #1251
- **Base:** `d05170b8cc082cffaf6c348411e82bea84b9632d`
- **Reviewed head:** `55d4bbf92e2d5f8f1b12aa0ffeddf57775fe0375` (`git fetch origin pull/1251/head` gives the same SHA; one commit)

**Verdict: changes required.** I found two P1 and two P2 defects. The sandbox also blocked all socket-based integration tests, so none of them ran (see the validation gaps).

## Invariants checked

- **Hello/Welcome token rule** (`takes_over`, `connect`, `Tokens`): after any lost message, the client still holds a token the server accepts (#1243). A stale connection cannot take the client from a live one.
- **Orphan state** (`disconnect`, `expire`, `drop_client`, `disconnect_other`): only the connection that orphaned a client can expire it. A takeover inside the grace keeps the client's attachment and lease.
- **TUI exit**: per the fragment, a clean exit releases leases at once.
- **Catalog**: unchanged. ctl and MCP never ask for `TAKEOVER`, so nothing in `CATALOG`, the exit codes or the feature bits changes. The skill text is unaffected.

mosh handles the token question differently. Its state is idempotent and resent until acknowledged (`transportsender-impl.h`), so there is no single-use secret that a lost reply can strand. That is the property the token rule needs.

## Blocking findings

### 1. P1: The retry backoff tops out at the same 30 s as the grace, so a give-up after a long outage can never resume
- **Where:** `tui/src/main.rs:97` (`BACKOFF = 30 s`), `main.rs:1260-1262` (the retry wait), `server/src/state.rs:46` (`ORPHAN_GRACE = 30 s`), `server/src/conn.rs:47-50`.
- **Trace (source-traced):**
  1. A path is down for about a minute. `lose()` runs and logins fail repeatedly, raising `tries` to 5.
  2. The network comes back slowly. The next attempt's Hello takes the client over, but its Welcome trickles in.
  3. After `HANDSHAKE` (10 s) the client gives up. `rejoin.discard()` drops the fresh `Forward`, which SIGKILLs its ssh (`ssh.rs:165`). The server sees that connection end, orphans the client and starts its 30 s timer.
  4. The client schedules the retry `min(1<<5, 30) = 30 s` later, then logs in again (up to `RELOGIN`, 10 s) before sending the Hello.
  5. The Hello therefore arrives at 30 s + login time, after `expire` has dropped the client. The result is `Missed::Dropped`: "the server let this client go".
- **Who is hurt:** the person at the terminal. This is the #1243 failure surviving in its most likely real-world form, and it is certain once `tries ≥ 5`.
- **Correction:** after a give-up that followed a sent takeover Hello, retry within the grace. For example, use the 2 s first step regardless of `tries`, or cap that wait so wait + `RELOGIN` stays well under `ORPHAN_GRACE`. Alternatively, make the grace exceed `BACKOFF + RELOGIN` plus margin; the grace length is the owner's choice.
- **Regression test:** a `lifecycle.rs` test using `relaying_ssh` with several `fail` logins, then `trickle 0`, then `relay`. It asserts the screen is drawn again and typing works after the last login. It goes red at head.

### 2. P1: The "confirmed" token is carried forward, not refreshed, so a client that was idle since its last takeover is let go when the next Welcome is lost
- **Where:** `server/src/state.rs:159-161` (`confirmed` copied from the old entry), with `state.rs:280-282`.
- **Trace (executed, scratch unit test `probe_idle_client_retry_after_lost_welcome`):**
  1. The client connects and sends a request, so T1 is confirmed.
  2. A takeover with T1 succeeds. The client reads Welcome(T2) and sends nothing on that connection. The connection ends.
  3. A takeover with T2 is accepted and the server rotates to T3, but that Welcome is lost.
  4. The retry with T2, the token the client actually holds, gets a **new client id**. The server accepts only T3 and T1.
- **Who is hurt:** any `TAKEOVER` client that follows the documented protocol ("Each Welcome replaces it", `proto/src/message.rs:328-330`). Today's TUI does not reach this: its control connection always sends `List` straight after the Welcome, and a pane failing mid-handshake ends the client anyway. But the server rule itself breaks the #1243 invariant, and the fragment's claim that "a reconnect that gave up mid-handshake can still resume" is only partly true.
- **Correction:** on a takeover, set `confirmed` to the token presented in the Hello, which the client has just proved it holds: `let confirmed = continued.and(takeover.map(|t| t.token));`. I applied this in scratch: the probe passes and all of the PR's own unit tests still pass. Replay protection is unchanged, because `a_wrong_or_used_token_starts_a_new_client` still retires the old token after a request.
- **Regression test:** the probe above, added to `server/tests/takeover.rs`.

### 3. P2: In `--ssh` mode the exit-time Detach can be killed in transit, and no test covers it
- **Where:** `tui/src/main.rs:505-513`, then `main.rs:516-517` and `ssh.rs:165`.
- **Trace (source-traced):**
  1. The TUI writes Detach to each pane's local forward socket and shuts the socket down.
  2. `drop(app)` drops the Rejoiner, whose `Forward::drop` SIGKILLs ssh at once, with no wait for Detach's `Done`.
  3. If ssh has not yet relayed the bytes, they are lost. The same happens if its TCP socket closes with unread incoming block output, which makes the kernel reset the connection and discard what was still unsent.
  4. The server then orphans a client that still holds the lease. A second client or an agent gets `LeaseHeld` for up to 30 s after what the person did as a clean Ctrl-] d.
- **Conflict with the PR's text:** the fragment (line 8) says block clients "release their leases at once".
- **Correction:** wait a short bound for each Detach's `Done` before stopping the forward.
- **Regression test:** a lifecycle test that exits cleanly through `relaying_ssh`, then has a second client `AcquireLease` within a few seconds. Today nothing goes red if `main.rs:508-512` is deleted.

### 4. P2: Several docs disagree with the code
- **`proto/src/message.rs`:**
  - `Takeover` (lines 126-128) is described as "the token the server last gave that client in its Welcome".
  - `Welcome.token` (lines 328-330) says "Each Welcome replaces it".
  - Both are now false, because the confirmed older token is also accepted.
- **`CAPABILITIES.md:58` (C33):** says `list` adds "a client entry per connection" and that `disconnect-client` "ends another client's connection". Orphans are now listed and can be disconnected without having any connection.
- **Fragment line 10 and the new `DECISIONS.md` row:** they say the control client lingers in `list` and that `rusty-mux` "leaves at once". In fact every detached block client also stays in `list` for 30 s, and `client-disconnected` is delayed by the same amount.

## Design questions (documented behaviour, owner to decide)

1. **A stale Hello can take the client from a live retry.** This is executed (`probe_stale_hello_steals_before_first_request`): it passes at base and fails at head. Between a retry's Welcome and its first request, a late Hello carrying the old token takes the client, and the TUI's `take_over` then fails with `Broken`. This follows from the new rule ("a request on the new connection retires the older one"), and no rule that accepts an older token can avoid it. It is hard to reach through the TUI, because the killed ssh's unsent bytes die with it. The new `DECISIONS` row says "to be confirmed on the PR", so it is not yet settled.
2. **Agents can't tell an orphan from a live client.** `list` gives orphans no "connected" field, and after a crash the lease release and `client-disconnected` come 30 s late. An agent can wait on `lease-changed` instead of polling, but `list` misleads it in the meantime.

## Optional improvements

- `a_client_whose_connection_ends_is_kept_for_a_reconnect` doesn't wait for the server to see the old connection's end, so it may test the live-takeover path instead. The orphan unit test does cover retention deterministically.
- `a_trickling_answer_is_given_up_in_time` detaches as soon as login 3 appears. It passes whenever the detach beats the retry's takeover, which is probably why it was flaky rather than always red. Waiting for the screen to be redrawn first, as the split-window test now does, would make it a real guard.
- `without_the_feature_a_client_goes_with_its_connection` polls `list` every 20 ms; it could wait for the `client-disconnected` event instead.

## Failure classes ruled out
- **Split stream, deadlines, silent truncation, outside config:** the diff touches no byte filter, frame deadline, reply limit or ssh arguments.
- **Last output:** the Detach is sent after the readers stop, so no output is affected.
- **Secrets:** no tokens are logged and no new files are written.
- **`Notify` wake caveats:** the code compares the `Rc<Notify>` only by identity (`ptr_eq`) and never waits on it.
- **Split-window test edit:** cannot pass vacuously (see above).

## Checks performed

All checks ran in scratch clones, not the reviewed tree.

| Check | Result |
|---|---|
| `cargo clippy -p rusty_mux_server -p rusty_mux_tui -p rusty_mux_ctl --all-targets -D warnings` | clean |
| `cargo fmt --check` | clean |
| `python3 .github/scripts/changes.py check` | exit 0, 541 fragments ok |
| `rusty_mux_server` unit tests | head 50 passed, 1 failed; base 49 passed, 1 failed. The failure is `a_client_of_another_user_is_refused`, which needs a socket. The new `an_orphan_expires_only_by_its_own_connection` passes at head and doesn't compile at base. |
| `rusty_mux_ctl` unit tests | 63 passed, 1 failed at both base and head (the failure needs a socket) |
| `rusty_mux_tui` unit tests | 30 passed, 1 failed at both base and head. `real_ssh_reads_one_owned_forward_of_the_exact_paths` fails because local OpenSSH 10.2p1 rejects the escaped `-L` spec; this is the host's ssh and predates the PR, but worth a separate look. |
| Integration tests (server `tests/`, TUI lifecycle, ctl `tests/`) | all fail in 0.00 s at both base and head: the sandbox refuses `socket(AF_UNIX)` with EPERM |
| Probes (scratch) | P1 and P2 as described above |

## Validation gaps

- None of the PR's new integration tests ran, nor the changed split-window test. Their results need CI or an unsandboxed run, including running the new `takeover.rs` tests at base.
- Findings 1 and 3 are source-traced. The lifecycle tests named above would execute them.
- Real-sshd timing of the exit-time Detach was not checked.
- Windows behaviour was not checked.