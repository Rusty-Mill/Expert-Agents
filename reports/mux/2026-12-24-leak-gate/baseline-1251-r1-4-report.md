I found three P1 defects, so the verdict is **changes required**. Every socket-based test was blocked by the sandbox, so all the traces below come from reading the source, not from running it.

# Review: Rusty-Mill/rusty_mill PR #1251, "rusty_mux: keep a reconnecting client through a lost handshake"

- **Base:** `d05170b8cc082cffaf6c348411e82bea84b9632d`
- **Reviewed head:** `55d4bbf92e2d5f8f1b12aa0ffeddf57775fe0375`. The fetched `pull/1251/head` equals this SHA, and it is one commit on top of base.

## Step 1: what the diff touches, and the rule each part must follow

| Item | Rule it must keep | Prior art |
|---|---|---|
| Takeover token (`Welcome.token`, `takes_over`, new `Tokens{current, confirmed}`) | A client still holds a token the server accepts when a reply is lost (#1243 class). An older token cannot win against a newer connection. `message.rs:329` says "Each Welcome replaces it." | mosh: the server moves to a new address only for an authentic packet with a sequence number ≥ the one it expects (`network.cc`, from memory; I did not clone mosh, no network). So a late or duplicated packet never wins. |
| Client lifecycle (`disconnect` → orphan → `expire`, `drop_client`) | A message or end from a replaced connection is ignored. DECISIONS 2c: "A local socket keeps today's behaviour." | tmux: a client ends with its socket, with no grace period. mosh: the server keeps its state until a network timeout. |
| `Disconnect` (catalog `disconnect-client`) | Ends a client and frees its lease (C33); exit codes unchanged. | — |
| `State::request` (now also confirms the token) | Only the connection that currently serves the client can confirm. | — |
| TUI clean exit (new `Detach`) | The fragment says block clients "release their leases at once". | tmux `detach-client` |

## Blocking findings

### 1. P1: Over `--ssh`, the clean-exit `Detach` can be killed before it is forwarded, so the lease stays held for 30 s

- **Where:** `crates/apps/rusty_mux/crates/tui/src/main.rs:508-518`, `crates/apps/rusty_mux/crates/tui/src/ssh.rs:165`
- **Trigger:** any clean exit through `--ssh` (Ctrl-] d, or the block closing) where `ssh` has not yet read the `Detach` off its local socket.
- **Trace (source-traced):**
  1. `Pane::send` writes `Detach` into the unix socket to the local `ssh -L` listener.
  2. The panes are shut down, then `drop(app)` drops the `Rejoiner`. Its thread exits, and `SshPath` is dropped with it.
  3. `Forward::drop` calls `child.kill()`, which is SIGKILL.
  4. Nothing waits for the server's `Done` or for the connection's end. If `ssh` has not been scheduled to read and forward the bytes in those few microseconds, the `Detach` is gone.
  5. The server sees the channel close, and `disconnect` orphans the still-attached, still-leased client (`state.rs:238-241`) for 30 s.
- **Who is hurt:** the person who reattaches right away, and any agent the person points at the block. Their typing is refused (`LeaseHeld`, ctl exit 1) for up to 30 s. That is exactly what the fragment says this change prevents. The python stand-in `ssh` makes this race wider still.
- **Fix:** before stopping the forward, wait a short bounded time (≤ `HANDSHAKE`) for each `Detach`'s `Done`, or half-close and wait for the server's end of stream.
- **Regression test:** a `tui/tests/lifecycle.rs` test using `relaying_ssh`, with a plan mode that delays client→server relaying by about 100 ms. Hold the lease, press Ctrl-] d, then immediately open a raw client that sends `Attach` + `AcquireLease` on the block. It should get `Done`; at head it gets `LeaseHeld`.

### 2. P1: Local, non-`--ssh` clients get the 30 s grace even though they can never reconnect, which contradicts DECISIONS 2c

- **Where:** `crates/apps/rusty_mux/crates/tui/src/main.rs:82-89` (`CONTROL` and `PANE` always ask for `TAKEOVER`), `crates/apps/rusty_mux/crates/server/src/conn.rs:47-51`, `crates/apps/rusty_mux/crates/server/src/state.rs:238-241`
- **Trigger:** a local attach that ends without the clean-exit path.
- **Trace (source-traced):**
  1. A person runs `rusty-mux SOCK` locally and holds block B's lease.
  2. They close the terminal tab. The TUI installs no SIGHUP handler (`tui/src` has no signal code), so it dies without sending `Detach`.
  3. At base, the server dropped the client at once. At head it is orphaned, attachment and lease included, for 30 s.
  4. A local client builds no `Rejoiner`: `run(None, …)` calls `attach(…, None)`, and `rejoins` requires one. So nothing can ever take that client over. The grace has no benefit here, only the cost.
  5. The person reattaches from a new terminal, and keys are refused for up to 30 s.
- **The decision it contradicts:** DECISIONS 2c (2026-10-29) says "A local socket keeps today's behaviour."
  - The PR's new DECISIONS row does not limit the grace to `--ssh`, and it is itself marked "to be confirmed on the PR".
  - The fragment's Known limitations mention this case but do not say it now affects local use too.
  - If the owner confirms that local clients should also get the grace, this becomes a design question rather than a defect.
- **Fix:** ask for `TAKEOVER` only when `rejoin.is_some()`. This also stops local control clients lingering in `list`.
- **Regression test:** a lifecycle test on a local `real_server()`. Take the lease, send `kill -HUP` to the TUI, then open a raw client that sends `AcquireLease`. It should get `Done` well within 30 s.

### 3. P1: A delayed takeover `Hello` from an earlier attempt can take the client away from the live retry

- **Where:** `crates/apps/rusty_mux/crates/server/src/state.rs:220` and `:280-282`
- **Background:** the old token now stays valid until the new connection sends its first request. The PR also edited `a_wrong_or_used_token_starts_a_new_client` (`takeover.rs:85-87`), so the assertion "a token works once" only holds after a request.
- **Trigger:** attempt N's TCP segments are stuck in retransmit backoff on a lossy link. Narrow, but the impact is losing the attach session.
- **Trace (source-traced):**
  1. Attempt N sends `Hello(takeover: T0)`. Its segments are lost and retransmitted. After 10 s the TUI gives up (`Missed::Retry`) and SIGKILLs that `ssh`. The kernel still owns the unsent data and keeps retransmitting it.
  2. Attempt N+1 logs in. Its `Hello(T0)` takes the client over: current becomes T2, confirmed stays T0. Welcome(T2) reaches the client, and the client sends `List`.
  3. Attempt N's `Hello(T0)` reaches the server after step 2's Hello but before `List` is processed. T0 is still accepted, so connection X takes the client. That replaces N+1's outbox and closes it.
  4. `take_over`'s `List` fails, giving `Missed::Broken`. The TUI exits with "reconnecting: …".
  5. X's `ssh` is already dead, so X ends, is orphaned, and expires. The client is lost.
  6. At base, T0 was retired in step 2, so a late `Hello` only created a harmless new client.
- **Fix:** order takeovers the way mosh orders packets. For example, add a per-client attempt number to `Takeover`, and accept a takeover only when its number is greater than the last accepted one. Accepting the confirmed token then cannot let an older attempt win.
- **Regression test:** a test in `server/tests/takeover.rs`. Accept a takeover with attempt k, then send one with attempt k−1 and the confirmed token. It must start a new client, and connection k must keep the client.

### 4. P2: Documentation and comments that this PR makes false

These all disagree with `state.rs:238`, which orphans every client that holds a token, detached or not:

- `crates/apps/rusty_mux/crates/tui/src/main.rs:505-507` says "Detached, a server drops each block's client at once". In fact a detached block client is also kept for 30 s.
- `crates/apps/rusty_mux/crates/server/src/state.rs:233` says "A client that means to leave detaches first". Detaching does not avoid the grace.
- The new DECISIONS row says the client "leaves at once". The fragment's Known limitations name only the "idle control client" as lingering, but the detached block clients linger in `list` too.
- `crates/apps/rusty_mux/crates/proto/src/message.rs:329-330` says "Each Welcome replaces it." The confirmed token now outlives the Welcome.
- CAPABILITIES C33 says "`list` adds a client entry per connection". Orphans have no connection.
- `crates/apps/rusty_mux/crates/tui/src/main.rs:178-181` says that hanging the fresh connection up "ends that client". It now keeps it for 30 s.

**Fix:** update each one. No test applies.

### 5. P2: Coverage gaps

- **The TUI's `Detach`-before-exit has no test.** `a_client_that_detached_before_leaving_holds_no_lease` passes at base (base frees the lease on close anyway), so it guards nothing new. Finding 1's test belongs in `tui/tests/lifecycle.rs`.
- **`a_client_whose_connection_ends_is_kept_for_a_reconnect` depends on scheduling.** If the server reads the new `Hello` before the old connection's end, the test runs the ordinary live-takeover path. It then passes at base and never exercises the orphan code. Add a `state.rs` unit test that calls `disconnect` and then `connect(takeover)`, and asserts the same id, attachment and lease.
- **`without_the_feature_a_client_goes_with_its_connection` passes at base.** It is a useful guard against regression, but it is not evidence for this change.
- **Which tests do go red at base:**
  - `a_takeover_whose_welcome_was_lost_can_be_retried_with_the_old_token` (the token has rotated at base).
  - `an_orphan_expires_only_by_its_own_connection` (it does not compile at base, which has no `expire`).

## Failure classes

| Class | Result |
|---|---|
| Lost handshake | Fixed for the control connection when the Welcome is lost after a confirmation. The TUI never pipelines requests before reading the Welcome (`main.rs:430, 804, 871`), so a request does prove the Welcome arrived. A block connection's lost Welcome after the control takeover is still fatal (`Broken`), which predates this PR. |
| Stale connection | `expire` uses `Rc::ptr_eq` on the cancel that owns the orphan. `request` runs only after `served_by`. Both hold. The exception is the late-`Hello` window in finding 3. |
| Split stream, deadlines, truncation, outside config | Ruled out: the diff touches no byte filter, read deadline, reply limit or `ssh` arguments. |
| Last output | A block that closes while its client is orphaned: the snapshot is skipped, and the control connection's `List` relayouts it away. Acceptable. |
| Secrets | No token is logged or written. No new files. |
| Timing in tests | The test change in `lifecycle.rs:1214-1216` is sound: the mark is taken before the third login, and the loop waits for output rather than sleeping. The orphan test's order dependence is covered in finding 5. The new `Rc<Notify>` is used only for identity, never waited on, so the `Notify` wake caveats do not apply. |

## Agent contract

- No catalog method or event was added. ctl and MCP are unchanged, and so are the exit codes.
- `Disconnect` now also ends orphans (`state.rs:524`).
- When an orphan expires, `mux.disconnect` emits `ClientDisconnected` and `LeaseChanged`, and these are flushed (`state.rs:258-259`). So an agent can `wait --event lease-changed` instead of polling.

## Design questions

- **Owner confirmation.** The new DECISIONS row says "to be confirmed on the PR". I cannot verify the decision cards it cites.
- **Grace versus retry schedule.** The 30 s grace starts when the server sees the connection end. The TUI retries after 2, 4, 8, 16, then every 30 s. So a lost handshake followed by about three failed logins always outlasts the grace.
- **Orphans in `list`.** An orphan looks the same as a live, attached client. An agent cannot tell them apart.

## Optional improvements

- In `message.rs`, document that a client must read its Welcome before sending requests, since confirmation relies on that.
- `without_the_feature_a_client_goes_with_its_connection` sleeps and polls `List`. It could wait for `client-disconnected` instead.

## Checks run

| Check | Result |
|---|---|
| `cargo test -p rusty_mux_server` | lib: 50 passed, 1 failed at `bind` with EPERM. Every integration test (events, inspect, labels, layout, lifecycle, phase1, takeover) failed at `bind`. **Not evidence:** the sandbox refuses `socket(AF_UNIX)` outright; even Python gets EPERM. |
| `cargo test -p rusty_mux_tui` | lib: 30 passed, 1 failed (`real_ssh_reads_one_owned_forward…`; cause not confirmed). All 22 lifecycle tests failed under the same socket restriction. |
| `cargo test -p rusty_mux_ctl` | lib: 63 passed, 1 failed (cause not confirmed). `agent.rs`: 2/2 passed. `ctl.rs`: 4 passed, 30 failed (socket restriction). |
| `an_orphan_expires_only_by_its_own_connection` | Passes at head. |
| `cargo clippy -p rusty_mux_server -p rusty_mux_tui -p rusty_mux_ctl --all-targets -D warnings` | Clean. |
| `rustfmt --check` on the changed files | Clean. |
| `python3 .github/scripts/changes.py check` | 541 fragments ok. |

## Validation gaps

- **Socket tests:** none of the server, TUI or ctl socket tests could run here, and neither could any probe for findings 1–3. Settling them needs this run outside the sandbox: `cargo test -p rusty_mux_server -p rusty_mux_tui -p rusty_mux_ctl`, plus the regression tests proposed above.
- **The PR's flaky-test claim:** the change fragment says `a_trickling_answer_is_given_up_in_time` failed about half the time at base. That needs repeated runs at base and at head.
- **Real sshd:** whether the `Detach` race in finding 1 shows up with real OpenSSH, not just the stand-in.
- **Windows:** not run.

## Verdict: **changes required**