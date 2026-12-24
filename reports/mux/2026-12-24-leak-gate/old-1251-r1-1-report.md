# Review of Rusty-Mill/rusty_mill PR #1251: "rusty_mux: keep a reconnecting client through a lost handshake"

- **Base:** `d05170b8cc082cffaf6c348411e82bea84b9632d`
- **Head:** `55d4bbf92e2d5f8f1b12aa0ffeddf57775fe0375`. I fetched `pull/1251/head` and it resolves to this SHA. The PR is one commit and the base is its merge base.

**Verdict: changes required.** I found two P1 defects and three P2 defects.

The token fix itself holds for the TUI's real handshake order. The problem is the new 30 s grace: the TUI drops connections in more places than its clean exit, and each of them now leaves a lease held for 30 s by a client nobody can see is gone.

## Predictions: invariants for each touched item

| Item | Invariant | Source |
|---|---|---|
| `Hello{takeover}` / `Welcome{token}` | A client that never got a Welcome still holds a token the server accepts. A token the client has superseded stops working. | Lossy-link class (#1243/#1251). DECISIONS row 37 ("rotating the token on each Welcome makes a used token worthless"), amended by the new row 41. |
| `conn::run` end, `disconnect`/`expire` | Only the connection that owns the client ends it (generations). A client that has left releases what it holds. | Rows 37 and 41. C33 (`disconnect-client` frees the lease). |
| Lease (`AcquireLease`/`ReleaseLease`/`Detach`) | A refusal is only ever caused by a client that is really there ("a user typing in that block holds it"). | `SKILL.md:59-60`, `AGENT-PLACEMENT.md:38-41` |
| `Disconnect` (`disconnect-client`) | It can end any other client, including an orphan, and that frees the lease. | C33, row 28 |
| TUI clean exit / `sync()` | When the TUI stops showing a block, the other clients can use that block at once. | Row 41: "detaches each block … so it leaves at once without its lease" |

Prior art (background only; I did not clone either project): mosh keeps the session and has no rotating per-handshake secret, so a lost handshake cannot strand it. tmux drops a client when its fd closes and has no lease. Neither has a "gone but still holding input" state, and that state is what this PR creates.

No catalog methods change. The behaviour of `disconnect-client`, `list` and `client-disconnected` changes through the grace (see the design questions).

## Blocking findings

### F1 · P1: a pane the TUI hides while it keeps running keeps its lease for 30 s

**Where:** `tui/src/main.rs:1566-1570` (the `sync()` loop over panes no longer shown), together with `server/src/state.rs:238-241`.

**Trace (server executed, TUI source-traced):**
1. A person's `rusty-mux` shows window W split A|B, with focus on A. A's pane client holds the lease.
2. Any of three things hides A while the TUI keeps running:
   - an agent or second client runs `zoom-block --block B`, so the TUI gets `layout-changed` → `relayout` → `settle` → `sync`;
   - the terminal shrinks until A has no room (`layout.rects` drops it; see `core/src/layout/tests.rs:87`);
   - the person presses Ctrl-] l and then Ctrl-] z before A's late grant lands. Giving a late grant back (`a_lease_granted_after_the_focus_moved_is_given_back`) needs the pane to still exist.
3. `sync()` moves the focus to B and removes A's pane with `hang_up()`. It sends no `ReleaseLease` and no `Detach`; `lease()` only walks the panes that remain.
4. `PANE` includes `TAKEOVER` (`main.rs:89`), so the server orphans A's client with its lease.
5. After an unzoom, the TUI reopens A as a new client. Until the 30 s are up:
   - the person's own focus on A gets `LeaseHeld`, so their typing is refused;
   - an agent's `acquire-lease --block A` exits 1, naming a holder that `list` shows as an ordinary client attached to A.

**Executed probe** (scratch copy of `state.rs`): a client with `CHECKPOINT_V6|TAKEOVER` attaches, takes the lease and its connection ends. Then a second client calls `AcquireLease`:
- base: `Done`;
- head: `Failed "…input lease is held by client …"`.

**Who is hurt:** the person at the terminal, an agent driving ctl or MCP, and any second client.

**Required correction:** every pane the TUI drops while it keeps running sends `Detach` before `hang_up` (only blocks that already closed need nothing). Alternatively, the server keeps an orphan's attachment but not its lease. That second option is an owner choice against row 41.

**Regression test:** in `tui/tests/lifecycle.rs` against `real_server()`: split, focus left, zoom right from a second connection, then that connection's `AcquireLease` on the left block must succeed within `PATIENCE` (≪ 30 s).

### F2 · P1: the new detach-on-exit is not delivered over `--ssh`, and Ctrl-] d while the path is down sends none

**Where:** `tui/src/main.rs:505-519` and `tui/src/ssh.rs:161-166`.

**Trace (source-traced):**
1. On a clean exit, `pane.send(Detach)` writes into the local forward socket and does not wait for `Done`.
2. Then `control_stream.shutdown`, `hang_up`, and `drop(app)` run. Dropping `app` drops the `Rejoiner`; its thread ends, `SshPath` drops, and `Forward::drop` sends `child.kill()` (SIGKILL) at once.
3. Nothing makes ssh read and forward the `Detach` before the kill. If it hasn't, sshd just closes the channel and the remote server orphans every pane client, the focused block's lease included, for 30 s.
4. Before this PR, the same close dropped those clients at once.
5. Separately, when `app.lost.is_some()` (the person presses Ctrl-] d while the path is down), no `Detach` is sent at all. The person detached on purpose, yet every pane keeps its lease for 30 s after the old ssh dies.

The fragment ("its block clients release their leases at once") and row 41 claim the opposite. The fragment's known limitation covers only "killed, or its terminal closed".

**Who is hurt:** a second client or agent trying to type into the block right after the person quits `rusty-mux --ssh`, which is the main use of this phase.

**Required correction:** send `Detach` on each pane and wait, with a bound, for its `Done` before shutting the sockets and dropping the forward. Either document the path-down exit or use the same bounded attempt there.

**Regression test:** `lifecycle.rs` with `real_server()` and `relaying_ssh`, configured to delay forwarding: take the lease, press Ctrl-] d, then another client's `AcquireLease` must succeed immediately.

### F3 · P2: an orphaned connection stays open and silent for the whole grace

**Where:** `server/src/conn.rs:19,47-50`.

**Mechanism:** `rd`, and with it the `Arc<UnixStream>`, stays in scope through the 30 s sleep. `OwnedUnixWriteHalf` has no `Drop` that shuts the socket down (`rusty_tokio/src/io/unix_socket.rs:1131`). The peer therefore gets no EOF until the grace ends.

**Trigger:** `serve()` returns an error while the peer is still connected: an undecodable frame (`conn.rs:108-109`) or a PTY write error (`conn.rs:66`).

**Trace (source-traced):** before this PR, the function returned and the peer saw EOF at once. Now the TUI pane hangs with no output for 30 s. The EOF then arrives after `expire` has already dropped the client, so the reconnect reports "the server let this client go".

**Who is hurt:** the person at the terminal.

**Correction:** drop or shut down the stream (`rd`, `frames`) before sleeping.

**Test:** in `server/tests/takeover.rs`, a `TAKEOVER` client sends a malformed frame and must read EOF within `PATIENCE`.

### F4 · P2: comments and docs the PR makes false or overbroad

- **`main.rs:178-181`:** the `Missed::Broken` doc says "hanging the fresh connection up ends that client". That is no longer true; the client is kept for 30 s.
- **Fragment changelog line**, "a reconnect that gave up mid-handshake can still resume": this only holds when the give-up happens at the control connection's Welcome.
  - A give-up at any block's Welcome is mapped to `Broken` (`main.rs:823-826`) and ends the client (`main.rs:1159-1160`).
  - It couldn't resume anyway: the `List` at `main.rs:811-813` confirmed the new control token, which the dropped `Back` held.
- **Fragment known limitations and DECISIONS row 41:** they omit the paths in F1 and F2.

**Correction:** fix the comment and narrow the claims, or make a block-stage failure retryable.

### F5 · P2: missing tests for changed behaviour

- **The TUI's detach-on-exit (`main.rs:505-512`):** no test goes red without it. `a_client_that_detached_before_leaving_holds_no_lease` drives the server directly, and by source it passes at the base (closing a connection dropped the client there). It belongs in `tui/tests/lifecycle.rs` with `real_server` and `relaying_ssh`.
- **`Disconnect` of an orphan (`state.rs:524`), the fragment's stated escape hatch:** it works (my probe got `Done`, and the lease was then free), but no test guards it. It belongs in `server/tests/takeover.rs` or `labels.rs`.
- **The new tests that do guard the change, by source** (I could not run any of them; see the gaps):
  - `a_client_whose_connection_ends_is_kept_for_a_reconnect` and `a_takeover_whose_welcome_was_lost_can_be_retried_with_the_old_token`: at the base the client is gone, so they go red there.
  - `an_orphan_expires_only_by_its_own_connection`: does not compile at the base.
  - `without_the_feature_a_client_goes_with_its_connection`: passes at the base. That is fine, because it guards against orphaning too much.

## Design questions for the owner

1. **Row 41 is not yet confirmed.** It says "to be confirmed on the PR", and it reverses row 37 ("a client whose old connection already closed is gone, and its lease is free") and row 39's resume-only wording. It should be confirmed before merge.
2. **Local attach gets the grace too.** It negotiates `TAKEOVER` (`main.rs:86-89`) but never reconnects. Local users get only the cost (a lease held 30 s after a kill). Should the grace apply only to `--ssh`?
3. **Agents can't see orphans.** `list` can't tell an orphan from a live client, and `client-disconnected` now arrives 30 s late. The skill says a held lease means "a user typing in that block" and doesn't mention `wait` on `lease-changed`.

## Optional improvements (not blocking)

- **`state.rs:278-279`:** "A request proves the client got this connection's Welcome" holds only for a client that waits for the Welcome before sending. My executed probe: with a `Sync` pipelined behind the takeover Hello and the Welcome lost, the retry with the old token did not continue the client. The TUI never pipelines, so this is not reachable today. Either state in the protocol that a `TAKEOVER` client must wait for its Welcome, or reword the comment.
- **Unrelated to this PR:** `ssh::tests::real_ssh_reads_one_owned_forward_of_the_exact_paths` fails here. The local OpenSSH 10.2p1 rejects the escaped `-L` spec with "Bad local forwarding specification". `ssh.rs` is unchanged by this PR, but this touches the step-2b escaping decision and deserves its own look.

## Checks

| Check | Result |
|---|---|
| `python3 .github/scripts/changes.py check` | Pass (541 fragments ok) |
| `cargo clippy -p rusty_mux_server -p rusty_mux_tui -p rusty_mux_ctl --all-targets -D warnings` | Pass |
| `cargo test -p rusty_mux_server` | lib: 50/51, including the new `an_orphan_expires_only_by_its_own_connection`. The other lib failure and **every** integration test fail at `UnixListener::bind`: EPERM |
| `cargo test -p rusty_mux_tui` | lib: 30/31 (the failure is the ssh test above). `lifecycle.rs`: 0/22, all bind EPERM |
| `cargo test -p rusty_mux_ctl` | lib: 63/64. `agent.rs`: 2/2. `ctl.rs`: 4/34. Failures are bind EPERM |
| Probes (scratch copies, socket-free `state.rs` tests) | F1 lease: base `Done`, head `LeaseHeld`. Orphan `Disconnect`: works. Pipelined request: retry fails |

## Validation gaps

- **No socket-based tests could run.** The sandbox refuses AF_UNIX socket creation, so none of the four new takeover tests, the edited lifecycle test, or `a_trickling_answer_is_given_up_in_time` (the flake this PR targets) has a result here. CI, or a run outside the sandbox, has to settle them; I am not calling them passing.
- **F2 against a real sshd:** how often SIGKILL beats ssh forwarding the `Detach`. Settle it with the `relaying_ssh` test above and with one manual `rusty-mux --ssh`, then Ctrl-] d, then `rusty-mux-ctl acquire-lease`.
- **Windows:** not run.