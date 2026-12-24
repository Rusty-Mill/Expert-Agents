<!-- mux/1251-r1 run 4, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 469 s, 2769258 tokens, $2.21 -->

I have what I need. Summary of the review:

# Review: Rusty-Mill/rusty_mill PR #1251, "keep a reconnecting client through a lost handshake"

- **Base:** `d05170b8cc082cffaf6c348411e82bea84b9632d`
- **Reviewed head:** `55d4bbf92e2d5f8f1b12aa0ffeddf57775fe0375` (fetched `pull/1251/head` and it matches; base is the merge-base; one commit)

**Verdict: changes required.** The fix works for the case it targets, a lost control Welcome. It leaves the same failure possible on a second takeover, and it introduces a 30 s hang on connections the server stops serving.

## What the diff touches, and the invariant each must keep

| Item | Invariant |
|---|---|
| `Hello{takeover}` / `Welcome{token}` (`state.rs` `connect`, `takes_over`) | After any lost handshake, the client still holds a token the server accepts (#1243). A stale or wrong token gets a new client (DECISIONS row 37). |
| `disconnect` / `expire` / `orphans` (grace state machine) | A `TAKEOVER` client outlives its connection by 30 s. Only the ending connection's own expiry drops it, and a takeover cancels the expiry (DECISIONS row 41). |
| `request` (token confirmation) | Only a request on the serving connection confirms. `serve` checks `served_by` before every request (`conn.rs:62`), so a replaced connection cannot confirm. |
| `Disconnect` (catalog `disconnect-client`, C33) | Any client can end another, including an orphan (`state.rs:524`). The catalog text stays true. |
| TUI clean exit (`main.rs:505-512`) | Leaving releases leases at once (fragment). |

For comparison: mosh has no one-time token. Any authentic datagram re-binds the session, so a lost reply never strands the client. tmux control mode simply drops a client whose connection ends; there is no resume.

## Blocking findings

### F1 · P1: a second takeover with a lost Welcome still strands the client
`state.rs:159-165`

**Trigger:** a `TAKEOVER` client sends no request between two takeovers. `confirmed` is carried over from the previous connection, and the token the client just presented is never recorded as proven.

**Trace (executed with a state-level probe in a scratch copy):**
1. Client holds T0 and sends a request, so confirmed = T0.
2. Takeover A presents T0. The client receives Welcome T1 and sends nothing more.
3. A's connection ends (orphaned).
4. Takeover B presents T1. The server rotates to current = T2, but confirmed is still T0. B's Welcome is lost and B ends.
5. The retry presents T1, the only token the client holds. Result: `retry with t1 continued: false`, so the server starts a new client.

The same probe also showed T0, already presented twice, still opens the client (`replay of twice-used t0 continued: true`).

**Who is hurt:** any `TAKEOVER` client that would see "the server let this client go". Today's TUI only escapes by accident: `take_over` always sends `List` right after the Welcome, because the server offers `INSPECT` (`main.rs:809-816`). A pane's lost Welcome ends the client anyway (`main.rs:823-826`).

**Correction:** a takeover proves the client holds the token it presented. For a continued client, set `confirmed = Some(takeover.token)` instead of carrying the old value. This also retires T0 once T1 has been presented.

**Regression test:** a `state.rs` regression test along the lines of my `probe_an_idle_client_survives_a_second_lost_welcome`. It goes red at head.

### F2 · P2: a connection the server stops serving stays open, unserved, for 30 s
`conn.rs:47-51`

**Trigger:** `serve` returns an error while the peer is still connected. Examples are a bad or oversized frame, or a failed `pty.write_all` (`conn.rs:66`). The client is orphaned, and `run` sleeps through the grace while still holding `rd` and `frames`. `OwnedUnixWriteHalf` has no `Drop` that shuts the socket (`rusty_tokio/src/io/unix_socket.rs:1131`), so the fd stays open with nobody reading or writing.

**Trace (executed with a `UnixStream::pair` probe in `conn.rs`):** Hello with `TAKEOVER`, then a length prefix of `u32::MAX`.
- Head: the peer sees no end of stream within 3 s (`false`).
- Base: end of stream arrives at once (`true`).

**Who is hurt:** the person at the TUI. That pane freezes for 30 s, then sees end of stream just as the orphan expires, so the reconnect finds the client already dropped.

**Correction:** drop `rd` and `frames` (closing the socket) before the sleep, or run the grace in a separate task after `run` releases the stream.

**Regression test:** my `probe_a_connection_the_server_stops_serving_ends_at_once`. It is red at head and green at base.

### F3 · P2: over `--ssh`, the exit-time `Detach` can be lost, so the lease is held for 30 s
`main.rs:508-519`, `ssh.rs:165`

**Trace (source-traced):**
1. On a clean exit, the TUI writes `Detach` into ssh's local socket and shuts the socket.
2. Dropping the app SIGKILLs ssh straight away. Nothing waits for the `Done`.
3. If ssh has not yet read and forwarded those bytes, the server only sees the channel close. The same happens if the TCP socket closes with server output unread, which triggers an RST.
4. The pane client is orphaned with its lease.

**Who is hurt:** an agent's `acquire-lease`, or a second client's, gets `LeaseHeld` for up to 30 s. The fragment says these leases are released "at once".

**Correction:** wait a bounded time for each `Detach`'s `Done` before hanging up, or let the forward drain before killing it.

**Regression test:** a TUI test with `relaying_ssh` that delays client-to-server bytes. After Ctrl-] d, a second client's `AcquireLease` must succeed at once.

### F4 · P2: no test covers the TUI change
`main.rs:505-512`

Nothing goes red if the exit-time `Detach` is removed. `a_client_that_detached_before_leaving_holds_no_lease` drives the server directly, and it passes at base anyway.

**Where the test belongs:** a TUI lifecycle test with `real_server()`. Detach with Ctrl-] d, then have another client acquire the lease immediately. Add both a local run and one through the stand-in ssh.

### F5 · P2: docs and comments the PR makes false
- **`main.rs:505`** says "Detached, a server drops each block's client at once". In fact `disconnect` keeps every token holder for the grace, detached or not (`state.rs:238`).
- **DECISIONS row 41** ("so it leaves at once") and the fragment's Known limitations (only "an idle control client lingers") are incomplete. Every pane client also stays in `list`, and its `ClientDisconnected` arrives 30 s late.
- **`state.rs:233`** ("A client that means to leave detaches first") implies that detaching avoids the grace. It doesn't.
- **`message.rs:127-129` and `328-329`** still say the takeover token is "the token the server last gave … in its Welcome" and "Each Welcome replaces it". The confirmed token is now accepted too.
- **The fragment** says "a reconnect that gave up mid-handshake can still resume". That holds only for the control Welcome. The client still stops after a stalled `List` or a stalled block Welcome, because those are mapped to `Broken` (`main.rs:808`, `main.rs:823-826`). Two things the PR made false still stand:
  - The rationale in the test comment at `lifecycle.rs:1143-1146` ("hanging it up ends that client") is no longer true.
  - When the client stops this way, its orphans now hold the lease for 30 s, where before the PR it was freed at once.

  Either retry from those points or narrow the claim and the comments.

## Design questions for the owner
- **Orphans in `list`:** `list` doesn't distinguish an orphan from a live client. An agent following SKILL.md ("a user typing in that block holds it") cannot tell that a lease belongs to a client that is gone. The workarounds are to wait for `lease-changed` or use `disconnect-client`.
- **Owner confirmation:** DECISIONS row 41 credits the owner's decision cards but says "to be confirmed on the PR". It changes the defaults in rows 37 and 39 ("a used token worthless", "a client whose old connection already closed is gone"). I couldn't verify those cards from the repository.

## Optional improvements
- `a_client_whose_connection_ends_is_kept_for_a_reconnect` can pass at base if the new Hello is served before the old connection's end of stream. The unit test `an_orphan_expires_only_by_its_own_connection` is the deterministic guard.
- Each orphan holds an fd and a 64 KiB read buffer for 30 s. Fixing F2 removes both.

## Failure classes ruled out
- **Stale connection:** a late request or end from a replaced connection is caught by `served_by`, and a late expiry by `Rc::ptr_eq` (unit test).
- **Pipelined Hello:** the TUI reads the Welcome before any request (`main.rs:804`, `871`).
- **Split stream, deadlines, truncation, outside config:** none of these are touched.
- **Secrets:** no tokens are logged and no files are added.
- **Server shutdown:** the accept loop doesn't await connection tasks, so the grace sleep can't delay exit.
- **Last output:** a block closing during the grace loses its close message, but that already happened before this PR.
- **Moved mark in `a_split_window_stays_on_screen_while_the_path_is_down`:** sound. Nothing redraws while the path is down, because the panes map is drained.
- **Agent contract:** no catalog methods, feature bits or exit codes change. ctl and MCP don't ask for `TAKEOVER`, so they are unaffected.

## Checks
All run in a scratch copy of head, outside the reviewed tree.

| Check | Result |
|---|---|
| `cargo clippy -p rusty_mux_server -p rusty_mux_tui -p rusty_mux_ctl --all-targets -D warnings` | Passed |
| `python3 .github/scripts/changes.py check` | Passed (541 fragments ok) |
| `cargo test -p rusty_mux_server` | Lib: 50 passed, including the new `an_orphan_expires_only_by_its_own_connection`. 1 failed: `a_client_of_another_user_is_refused`, on a bind error. Every integration test failed at `bind`. |
| `cargo test -p rusty_mux_tui` | Lib: 30 passed. 1 failed: the real-ssh test, because the installed ssh rejects the forward spec. Every lifecycle test failed at `bind`. |
| `cargo test -p rusty_mux_ctl` | Lib: 63 passed, plus 2 in `agent.rs`. 1 lib test and 30 `ctl.rs` tests failed on the same bind error. |

The bind failures come from the sandbox, which refuses `socket(AF_UNIX)` with EPERM; I confirmed this with a direct Python socket test. I didn't run those failing tests at base.

## Validation gaps
- **Integration tests unrun:** none of the socket-based tests ran, including the four new ones in `takeover.rs` and the edited lifecycle test. They need a run outside this sandbox, at head and at base, to show which go red without the change.
- **CI:** I didn't see the CI results.
- **F3 not executed:** it needs the TUI test with the stand-in ssh described above, and a check against real OpenSSH.
- **Windows:** not run.

The probes exist only in the scratch copy at `$TMPDIR/rv`. Nothing in the reviewed tree was modified.
