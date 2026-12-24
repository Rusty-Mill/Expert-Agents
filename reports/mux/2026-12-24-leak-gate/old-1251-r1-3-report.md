# Review: Rusty-Mill/rusty_mill PR 1251, "rusty_mux: keep a reconnecting client through a lost handshake"

**Verdict: changes required.** The PR fixes the lost-handshake bug for `--ssh` reconnects. It also introduces a P1: after a TUI ends without detaching, a new TUI on the same block cannot type. Three P2 findings cover comments and docs the PR makes false, and missing tests.

Several things could not be run here. The sandbox refuses AF_UNIX sockets (`socket()` itself fails with EPERM), so no server, TUI or ctl integration test, and no probe of my own, ran. Every finding below is traced from the source, not executed.

| | |
|---|---|
| Base | `d05170b8cc082cffaf6c348411e82bea84b9632d` (the merge-base) |
| Head | `55d4bbf92e2d5f8f1b12aa0ffeddf57775fe0375`; the fetched `pull/1251/head` matches it |
| Commits | one: `55d4bbf92` |

## Step 1: what the diff touches, and the invariant each must keep

- **Takeover `Hello` / `Welcome` token rotation** (`state.rs` `connect`, `takes_over`). Invariant (2a row, DECISIONS:37): a stale or wrong token gets a new client and leaves the original alone. Lossy-link class (#1243, #1251): a client whose `Welcome` was lost still holds a token the server accepts.
  - mosh has no rotating token. The session key is fixed and state sync is idempotent, so a lost packet costs nothing (`transportsender-impl.h`).
- **Connection end: orphan grace and expiry** (`conn.rs:47-50`, `disconnect`, `expire`). Invariant: only the connection that owned the client can expire it (generation check). A detached or hidden client releases what it holds.
  - mosh keeps the session with no timeout by default. tmux drops a client when its socket closes, but tmux has no leases.
- **`Disconnect` of an orphan** (`state.rs:524`). Invariant (C33, DECISIONS): any client may end any other, and ending the lease holder frees its lease.
- **TUI `Detach` before a clean exit** (`main.rs:505-512`). Invariant (2c row, DECISIONS:39): a deliberate exit releases the client's leases. Also: "A local socket keeps today's behaviour."
- **No catalog method or feature bit changes.** `client-disconnected` and `lease-changed` timing changes for `TAKEOVER` clients, and agents can wait on both events.

## Blocking findings

### P1. A new TUI on a block left by a killed TUI can never type

- **Where:** `server/src/state.rs:238-241` and `server/src/conn.rs:47-50`, together with the existing `tui/src/main.rs:81-89`, `:986-990`, `:1397` and `:1457-1474`.
- **Trigger:** a `rusty-mux` that ends without sending `Detach`:
  - killed, or its terminal or hosting ssh session closed (SIGHUP);
  - or it exits through `Missed::Broken`, or while `app.lost` is set.

  Then a new `rusty-mux` attaches the same block within 30 s. This happens on a **local socket too**: `CONTROL` and `PANE` ask for `TAKEOVER` on every socket, and the server grants the grace to any client that holds a token. The 2c row says "a local socket keeps today's behaviour", but locally there is no reconnect for the grace to serve.
- **Trace (source-traced):**
  1. TUI A holds block X's lease and is killed.
  2. The server sees A's pane connection end. `disconnect` finds a token, so it moves A's client to `orphans` and keeps the attachment and lease.
  3. TUI B starts on X. On `Ready` it runs `sync`, then `lease`, then `AcquireLease`.
  4. The server answers `Failed` with `LeaseHeld` (`core/src/mux.rs:529`). B's `Pane::take` sets `leased = false`.
  5. Every key B's user types is dropped silently, because `Action::Input` only sends when `p.leased` is set (`main.rs:1397`).
  6. At 30 s the orphan expires and the server sends `LeaseChanged { holder: None }` on B's pane connection. B ignores it: `on_event` and `Pane::take` don't handle `LeaseChanged`.
  7. B asks for the lease again only on its next `sync`: a terminal resize, a focus move, or a layout change. In a one-block window, focus can't move.
- **Before this PR:** `disconnect` dropped A at once (base `state.rs:214-220`), so the lease was free when B asked.
- **Who is hurt:** the person at the terminal. Their new session looks live but won't take input. The fragment's "keeps its lease for up to 30 s" understates this: B never recovers on its own.
- **Required correction (either or both):**
  - **(a)** Have the TUI negotiate `TAKEOVER` only when it can rejoin (`--ssh`). The local behaviour then matches the 2c row.
  - **(b)** Have the TUI request the lease again when its focused pane sees `LeaseChanged { block, holder: None }`, or when a lease request is refused with `LeaseHeld`.
- **Regression test:** a `tui/tests/lifecycle.rs` test against `real_server()`.
  1. Start TUI A on a block and `type_until` it echoes.
  2. Kill A with `signal(pid, "KILL")`.
  3. Start TUI B on the same block and `type_until(b"echo two-$((1+1))\r", b"two-2")`, with a patience above 30 s.

  At head, B never shows `two-2`. With (b) it shows it after the grace; with (a), at once on a local socket.

### P2. The comments and docs say a clean exit leaves at once; the server keeps every client 30 s

- **Where:**
  - `tui/src/main.rs:505-507`: "Detached, a server drops each block's client at once"
  - `docs/projects/mux/DECISIONS.md:41`: "so it leaves at once without its lease"
  - `changes/2026-10-30-mux-reconnect-grace.md:9`: says only the control client lingers
- **Trace (source-traced):**
  1. The TUI sends `Detach` on each pane, then shuts its sockets.
  2. `disconnect` (`state.rs:238`) checks only for a token, not for an attachment, so every detached pane client is orphaned as well.
  3. All N+1 clients stay in `list` for 30 s, and each one's `client-disconnected` event arrives 30 s late.
- **Who is hurt:** an agent with a `watch` `on client-disconnected` rule, or one reading `list`, sees ghost clients for 30 s after the user exits cleanly. The lease part of the claim is true, because `Detach` calls `unattach`, which drops the lease (`core/src/mux.rs:569-578`).
- **Required correction (one of):**
  - drop a detached `TAKEOVER` client when its connection ends;
  - or correct all three texts, and name the delayed `client-disconnected` event in the fragment's known limitations.
- **Regression test:** in `server/tests/takeover.rs`:
  1. Client A (`TAKEOVER`) attaches, then sends `Detach`, then drops.
  2. A watcher that has `LABELS` waits for `ClientDisconnected { client: A }` within `PATIENCE`, as `labels.rs:178` does.

  This is red at head (the event comes after 30 s) and green with the server fix.

### P2. Earlier decision rows and the `Missed::Broken` comment no longer match the code

- **Where:** `DECISIONS.md:37`, `DECISIONS.md:39` and `tui/src/main.rs:178-180`.
- **What each says, and what the code now does:**
  - **2a row (`:37`):** "A client whose old connection already closed is gone, and its lease is free", and "rotating the token on each Welcome makes a used token worthless". Now an orphan is kept for 30 s, and an older token stays valid until a request arrives. A resumed pane sends no request until the user types (`main.rs:1681-1683`), so its first token can stay valid across several reconnects.
  - **2c row (`:39`):** "if the server has let a client go meanwhile (its connections closed first …)". Closing the connections no longer lets a `TAKEOVER` client go.
  - **`Missed::Broken` comment:** "hanging the fresh connection up ends that client, so there is nothing left to continue". The client is now kept 30 s, and the confirmed token is still accepted, so a retry could succeed. Instead the TUI stops with "reconnecting: …", which `a_takeover_that_stalls_midway_stops_the_client_in_time` tests.
- **Status of these rows:** both are "Claude's defaults … for review", not owner decisions. The new row 41 says "to be confirmed on the PR", and I found no confirmation in the repo.
- **Required correction:** mark rows 37 and 39 as superseded by row 41 where they conflict. Rewrite the `Broken` comment, or decide whether `Broken` should now retry (see the design questions).
- **Test:** none needed; this is a docs fix.

### P2. Two changed behaviours have no test that goes red without them

1. **TUI `Detach` on a clean exit** (`main.rs:508-512`). No TUI test covers it. The server test `a_client_that_detached_before_leaving_holds_no_lease` sends `Detach` itself, so it passes at base and at head, and it doesn't test the TUI.
   - **Test needed:** a `lifecycle.rs` test against `real_server()`. Detach the TUI with Ctrl-] d. A plain client then sends `Attach` and `AcquireLease` and must get `Done` at once. Without the TUI change it gets `LeaseHeld`.
2. **`Disconnect` of an orphan** (`state.rs:524`). The fragment's mitigation ("another client can still end it with `Disconnect`") is untested.
   - **Test needed:** a `takeover.rs` test.
     1. A client with `TAKEOVER` holds a lease, then drops its connection.
     2. A second client disconnects it and must get `Done` (not `UnknownClient`) and see `LeaseChanged { holder: None }`.
     3. A takeover with the first client's token then gets a new id.

## Failure classes ruled out or not applicable

- **Lost handshake (control connection):** fixed. `confirmed` is set only by a request the connection serving the client sends. The TUI never sends a request before reading `Welcome` (`welcome()` comes before `call`), so a request does prove the token arrived. The control connection confirms on its first `CreateSession` or `List` and on every 5 s `Sync`.
  - The new test `a_takeover_whose_welcome_was_lost_can_be_retried_with_the_old_token` would fail at base for each half of the fix: without the orphan or without `confirmed`.
- **Lost handshake (pane connection):** a lost pane `Welcome` ends the client through `Missed::Broken` either way, so pane token reuse isn't reachable from the TUI.
- **Stale connection:** `expire` compares the owning `cancel` (`Rc::ptr_eq`). `connect` removes the orphan entry, and `served_by` guards both `serve` and `disconnect`. A connection that was taken over and then ends returns `false` and doesn't arm a timer. A re-orphaned client is expired only by its newest connection, and the unit test covers that.
- **Stale `Hello(T0)` arriving late:** it could take the client back only in the window between a successful takeover's `Welcome` and its first `List`. In that window base behaved no better. I ruled it out as not new.
- **Split stream, deadlines, outside config:** the diff doesn't touch frames, filters, the `answer` deadline or the ssh options.
- **Last output:** `Detach` goes out after `stop` and before the sockets shut. Unix and ssh-forwarded streams deliver it before EOF, and output after `stop` was never drawn anyway.
- **Silent truncation:** not touched.
- **Secrets:** no token is logged. The only `{other:?}` prints are of non-`Hello` messages, and `Welcome` with a token is not printed on any new path. No new files.
- **Events during the grace:** they are not queued for the orphan (`send_frame` finds no outbox). The screen comes back by snapshot and the layout by `List`, the same as base when the old connection went silent.
- **Timing in tests:** see the optional improvements. Nothing relies on `Notify` wake ordering.
- **Agent contract:** no catalog, ctl or MCP change, and ctl and MCP don't negotiate `TAKEOVER`, so `acquire-lease` and friends are unaffected. Exit codes keep their meanings. Agents can wait on the delayed effects with `wait --event lease-changed` or `client-disconnected`, so they don't need to poll.

## Design questions for the owner

- **The 30 s grace against the retry backoff.** The TUI's backoff grows 2, 4, 8, 16, then 30 s, and each attempt also has a 10 s handshake. Suppose one attempt lands a takeover and then fails, and the path stays down. After two or three failed logins, the orphan expires before the next try, and the person gets "the server let this client go". Should the grace cover the backoff, or should the backoff be capped below the grace while an orphan is pending?
- **Should `Missed::Broken` retry now?** The grace and the confirmed token make a retry possible after the control client was taken over.
- **The lease held after a crash.** Even with the TUI fixed, an agent's `acquire-lease` gets exit 1 for up to 30 s after a user's terminal dies. Row 41 accepts this, but it awaits the owner's confirmation.

## Optional improvements (not blocking)

- `without_the_feature_a_client_goes_with_its_connection` polls `list` with 20 ms sleeps. It could wait for `ClientDisconnected`, as `labels.rs:178` does.
- `a_client_whose_connection_ends_is_kept_for_a_reconnect` and the lost-`Welcome` test drop the old connection and take over at once. At base they would pass if the server read the new `Hello` before the old EOF. Nothing observable marks the orphaning, so they guard only with high probability.

## Checks run

| Check | Result |
|---|---|
| `cargo test -p rusty_mux_server` (lib) | 50 passed, 1 failed: `a_client_of_another_user_is_refused`, bind blocked by the sandbox (EPERM). Includes the new `an_orphan_expires_only_by_its_own_connection`, which can't compile at base. |
| `cargo test -p rusty_mux_server` (integration: `events`, `inspect`, …) | Every test failed at socket bind (EPERM). Not a result. |
| `cargo test -p rusty_mux_tui --lib --bins` | 30 passed, 1 failed: `real_ssh_reads_one_owned_forward_of_the_exact_paths`. The host's `ssh` rejects the `-L` spec. That test is in `ssh.rs`, which the PR doesn't touch; I didn't check it at base. |
| `cargo test -p rusty_mux_ctl --lib --bins` | 63 passed, 1 failed: `the_library_refuses_bridge_without_connecting`, socket EPERM. |
| `cargo test --no-run` for server, tui and ctl | Every test target compiles. |
| `cargo clippy -p rusty_mux_server -p rusty_mux_tui -p rusty_mux_ctl --all-targets -- -D warnings` | Clean. |
| `python3 .github/scripts/changes.py check` | "541 fragment(s) ok", exit 0. |

## Validation gaps

- **Integration tests, at head and base:** `server/tests/takeover.rs` (four new tests and one changed), the `tui/tests/lifecycle.rs` change, and all ctl tests. Run them on CI or on an unsandboxed Linux host, at head and at base, to settle which tests guard anything.
- **The P1 trace:** run the kill-then-reattach lifecycle test described above.
- **The fragment's claim:** that `a_trickling_answer_is_given_up_in_time` now passes reliably. Settle it with about 20 repeated runs at base and at head.
- **Not checkable here:** real sshd behaviour and Windows (the `--ssh` path is Unix-only anyway).
- **Owner confirmation for row 41:** not visible in the repository.