I'm requesting changes on PR 1251: there are four blocking findings, one P1 and three P2. The server now keeps a client alive for 30 s after its connection ends. But in the TUI, a reconnect that stalls on a block connection still makes `rusty-mux` exit, so the PR's claim that a reconnect that gave up mid-handshake "can still resume" is only half true. The sandbox blocks AF_UNIX sockets entirely, so none of the socket-based tests could run here.

**Pinned review**
- Repository Rusty-Mill/rusty_mill, PR **#1251**
- Base `d05170b8cc082cffaf6c348411e82bea84b9632d` (it is the merge-base)
- Head `55d4bbf92e2d5f8f1b12aa0ffeddf57775fe0375`. `git fetch origin pull/1251/head` returned exactly this SHA.
- One commit, 7 files.

## Step 1: invariants for what the diff touches

| Item | Invariant (source) |
|---|---|
| `Hello`/`Welcome` takeover, `takes_over` | A lost Welcome leaves the client holding a token the server accepts, and the lease comes back (#1243; new row at DECISIONS:41). A request on the new connection retires the older token (DECISIONS:41). |
| `disconnect`/`expire`/`orphans` | A `TAKEOVER` client is kept 30 s and then dropped, unless a takeover arrived. Only its own connection's expiry drops it (state.rs:250-258). |
| `request()` confirming the token | "A request proves the client got this connection's Welcome" (state.rs:278-282). |
| `disconnect-client` (catalog) | Ends any other client, now orphans included (schema.rs:693, state.rs:524). |
| TUI clean exit | The block clients release their leases at once (fragment, DECISIONS:41). |
| TUI `take_over`/`Missed` | After this PR, hanging up the fresh path no longer ends the client. A retry is possible for 30 s. |

## Blocking findings

### 1. P1: a lost handshake on a block connection still ends the TUI, and the retry token is already retired
- **Where:** `tui/src/main.rs:807-826` (block `reach` errors become `Missed::Broken`), `main.rs:1159-1161` (`Broken` ends the client), `server/src/state.rs:280-282`.
- **Trigger:** a block connection's Welcome arrives later than `HANDSHAKE` (10 s) during a reconnect. This is the same slow-path trigger as `a_trickling_answer_is_given_up_in_time`, but on connection 1 instead of 0.
- **Trace** (source-traced, plus the server half executed):
  1. The path is lost and a fresh ssh comes up.
  2. The control Hello is sent with T0, and its Welcome with T1 is received.
  3. `take_over` sends `List` (`main.rs:811`). The server sets `confirmed = T1`, which retires T0.
  4. The block connection's Welcome trickles past the deadline. `reach` fails, the error becomes `Missed::Broken`, and `rejoin.discard()` runs.
  5. The main loop calls `end(Ended::Failed("reconnecting: …"))`, so `rusty-mux` exits.
- **Who is hurt:** the person at the terminal loses their session view.
- **What the server is left holding:** `app.lost` is set, so no `Detach` is sent. The control client and every block client stay orphaned, leases included, for 30 s.
- **Retrying is not enough on its own.** `Plan.me` is still T0. My scratch probe (`probe_control_token_retired_before_block_handshake`) printed `retry with T0 continued = false`.
- **Docs this makes false:**
  - The fragment's "a reconnect that gave up mid-handshake can still resume".
  - `Missed::Broken`'s doc comment, "hanging the fresh connection up ends that client, so there is nothing left to continue" (`main.rs:177-181`).
  - "Taken over: from here on, a failure ends the client" (`main.rs:808`).
- **Required correction:** after the control takeover succeeds, carry the new control token, and any block tokens already received, back to the main loop. Then treat the failure as a retry, since the server now keeps the clients. Alternatively, narrow the fragment and DECISIONS claims to the control connection and fix the comments.
- **Regression test:** a TUI lifecycle test using `relaying_ssh(.., &["relay", "trickle 1"])`. It should assert a third login, the window drawn again, and a clean detach. It goes red at head.

### 2. P2: a detached client is not dropped "at once"; every block client stays in `list` for 30 s
- **Where:** `tui/src/main.rs:505-507`, DECISIONS:41 ("so it leaves at once"), and the fragment's known limitation ("an idle control client lingers").
- **Trace** (executed): `disconnect` orphans any client that holds a token, whether or not it is attached (`state.rs:238-241`). Probe `probe_detached_client_is_still_orphaned` printed `orphaned = true, still in model = true`.
- **Who is hurt:** after a clean exit, an agent running `rusty-mux-ctl list` sees the control client *and* every block client for 30 s. The leases are released, so typing is not blocked.
- **Required correction:** either drop a client on a clean end of stream when it is detached, or fix the comment, the DECISIONS row and the fragment to say all its clients linger.
- **Regression test:** a server test that detaches, closes, then asserts what `list` shows.

### 3. P2: older docs now contradict the new behaviour
- **DECISIONS:37 (step 2a row)** still says "A client whose old connection already closed is gone, and its lease is free" and "rotating the token on each Welcome makes a used token worthless".
- **DECISIONS:39 (step 2c row)** still says "its connections closed first".
- **`proto/src/message.rs:126-127`** says the token is "the token the server last gave that client in its Welcome".
- **`proto/src/message.rs:328-329`** says "Each Welcome replaces it".
- **Required correction:** amend these. In DECISIONS, use the file's own supersede convention: strike the old text and add "Superseded by", as on DECISIONS:6.

### 4. P2: no test covers the TUI's detach-on-clean-exit
- **Where:** `main.rs:508-512`.
- `a_client_that_detached_before_leaving_holds_no_lease` sends `Detach` itself, so it never exercises the TUI. By source trace it also passes at base: `detach` releases the lease there too.
- **Required test:** a lifecycle test where the TUI attaches, Ctrl-] d runs, and a second client acquires the lease well within 30 s. Without the change it goes red, because the lease is held for the grace.

## Step 2: failure classes

| Class | Result |
|---|---|
| Lost handshake | Control Welcome lost: fixed, and `a_takeover_whose_welcome_was_lost…` covers it. Block Welcome lost: Finding 1. |
| Stale connection | Ruled out. `served_by` gates requests (conn.rs:62). `expire` compares the connection's cancel handle by pointer (state.rs:251-255), so a superseded connection's timer does nothing. I traced the re-orphan sequence A → B → B ends. |
| Split stream, silent truncation, outside config | Not touched by the diff. |
| Deadlines | The server waits a fixed 30 s. The TUI's `HANDSHAKE` is unchanged. |
| Last output | Events for an orphan reach `send_frame`, which finds no outbox and returns without panicking. When the grace ends, `expire` flushes the release events (`lease-changed`). |
| Secrets | Tokens are never printed. The `Debug` on `Tokens` is not used in any log. No new files. |
| Timing in tests | The new server test polls a visible condition under a deadline. The unit test is deterministic. No new `Notify` waits. |

## Step 3: agent contract

- No catalog method changes.
- Only the TUI asks for `TAKEOVER` (`main.rs:86`, `89`), so ctl and MCP connections get no grace.
- `disconnect-client` works on orphans.
- Exit codes are unchanged.
- An agent can wait on `lease-changed` instead of polling.

## Design questions (owner)
- **Orphans look like live clients.** `list` does not mark them, so an agent gets `LeaseHeld` from a client that is gone for up to 30 s. SKILL.md says "a user typing in that block holds it". Should `Entry::Client` carry a connected flag, or should SKILL.md tell agents to wait for `lease-changed`?
- **The old token can stay valid indefinitely.** It is retired only by a request on the new connection. A block connection that never sends one after a takeover keeps its older token working.
- **Owner confirmation is pending.** The DECISIONS:41 row says "to be confirmed on the PR". I could not check the decision cards it cites.

## Optional improvements
- `a_client_whose_connection_ends_is_kept_for_a_reconnect` is racy at base: the server could read the new Hello before the old connection's end. It could close the old connection and wait for that before taking over.
- The number of orphans has no cap. Socket peers are trusted, so this is low priority.

## Checks
| Check | Result |
|---|---|
| Pin: `FETCH_HEAD` equals head | ✔ |
| `cargo clippy -p rusty_mux_server -p rusty_mux_tui -p rusty_mux_ctl --all-targets -D warnings` | ✔ clean |
| `python3 .github/scripts/changes.py check changes` | ✔ 541 fragment(s) ok |
| `cargo test -p rusty_mux_server --lib` | 50 pass. 1 fails, `a_client_of_another_user_is_refused`, on sandbox `bind` EPERM; the PR doesn't touch it. The new `an_orphan_expires_only_by_its_own_connection` passes. It would not compile at base, where `disconnect` returns `()`. |
| `cargo test -p rusty_mux_server --tests` (incl. `takeover.rs`) | ✘ could not run: all fail at `UnixListener::bind`, EPERM |
| `cargo test -p rusty_mux_ctl`, `-p rusty_mux_tui` | No-socket unit tests pass. The other 53 fail on AF_UNIX EPERM, and none of the socket tests ran. |
| Probes (scratch copy, removed afterwards) | Executed. Results as in Findings 1 and 2. |

**Validation gaps:**
- The new `takeover.rs` tests, the edited `lifecycle.rs` test, and every base-versus-head comparison of the socket tests are unrun. They need an environment that allows AF_UNIX sockets; CI or a local run would settle them. For those tests I relied on the source trace instead.
- Real sshd and Windows behaviour was not tested.

## Verdict: **changes required**