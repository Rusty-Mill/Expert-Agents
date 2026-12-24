## Review of Rusty-Mill/rusty_mill PR #1251: changes required

- **Base:** `d05170b8cc082cffaf6c348411e82bea84b9632d`
- **Head:** `55d4bbf92e2d5f8f1b12aa0ffeddf57775fe0375`. `git fetch origin pull/1251/head` returned this SHA, so the review is pinned to it.
- **Scope:** one commit (`55d4bbf92`), touching `server/src/{conn,state}.rs`, `server/tests/takeover.rs`, `tui/src/main.rs`, `tui/tests/lifecycle.rs`, `DECISIONS.md` and one change fragment. The catalog and ctl/MCP are not touched.

The server side is sound: stale connections are ignored, the grace expires only for its own connection, and orphans stay listed and can be disconnected. The problems are on the TUI side. The client only detaches at a clean exit, and on `--ssh` even that isn't guaranteed. Every other way the TUI hangs up a block now leaves a client holding the block's lease for 30 s.

### Invariants checked (step 1)

| Touched item | Invariant | Result |
|---|---|---|
| `connect`/`takes_over` | After any lost reply, the client still holds a token the server accepts, and the lease comes back (#1243, #1251) | Holds for one lost Welcome; see design question D1 for two in a row |
| `disconnect`/`expire`/`orphans` | Only the connection's own grace drops the client; a takeover during the grace keeps it | Holds (`state.rs:250-260`, compared with `Rc::ptr_eq`) |
| `State::request` confirmation | A connection that was taken over can't confirm a token | Holds: `serve` checks `served_by` before every request (`conn.rs:62`) |
| `Disconnect` (C33) | Any client can end any other client, orphans included | Holds (`state.rs:524`); orphans are listed via `mux.clients()` (`state.rs:570`) |
| TUI exit and hidden blocks | "A client that means to leave detaches first" (`state.rs:233`, DECISIONS 2026-10-30), and a hidden block gives up what it holds | **Broken**, findings 1 and 2 |

For comparison (from what mosh and tmux are known to do; I didn't clone them for this review): mosh never ties server state to a connection, and any authenticated datagram resumes the session without rotating per-connection secrets. tmux control mode drops a client as soon as its connection ends, and detaching is an explicit command.

### Blocking findings

**1. P1: a block the TUI hides keeps its lease for 30 s, locking out an agent and the same person.** *Executed on the server side; source-traced in the TUI.*
- **Where:** `server/src/state.rs:238-241` now keeps every `TAKEOVER` client whose connection ends. `tui/src/main.rs:1565-1570`: `sync()` calls `pane.hang_up()` on blocks that are no longer visible, without sending `Detach`. The new `Detach` loop (`main.rs:508-512`) only runs at exit.
- **Trigger:** another client hides the focused block. The TUI's own zoom always zooms the focused block, so it can't cause this.
- **Trace:**
  1. A person views window W split into A and B, focused on A, so A's pane holds A's lease.
  2. An agent runs `rusty-mux-ctl zoom-block --block B`.
  3. The TUI's `visible()` now returns only B. `sync()` moves the focus to B and hangs up A's pane while it still holds the lease. `lease()` never sees that pane again, so no `ReleaseLease` is sent.
  4. On the server, `disconnect()` turns A's client into an orphan, and it keeps A's lease.
  5. The agent's `acquire-lease --block A + terminal.send-keys …` fails with exit 1, `LeaseHeld`, for up to 30 s.
  6. After an unzoom, the person focuses A. The TUI opens a new client for A, and its `AcquireLease` is refused by the person's own orphan. `leased` becomes false, and keys are dropped silently (`main.rs:1397`) until a later `sync()` asks again.
- **Probe:** a `State`-level probe in a scratch copy: a pane attaches and takes the lease, its connection ends without `Detach`, then another client asks for the lease. Head: `Err(LeaseHeld …)`. Base: `Ok(())`.
- **Fix:** send `Detach` before every deliberate hang-up (the loop in `sync()`, and any other non-takeover drop of a `Pane`).
- **Regression test:** in `tui/tests/lifecycle.rs` against `real_server()`. Split a window, have a raw client send `Zoom` on the other block, then have a raw client `AcquireLease` the hidden block within about 1 s. It goes red at head.

**2. P1: on `--ssh`, the exit-time `Detach` can be lost because ssh is SIGKILLed right after it is written.** *Source-traced.*
- **Where:** `tui/src/main.rs:505-517` writes the `Detach` frames to the local `-L` socket and shuts it down. Then `drop(app)` and `drop(kept)` run `Forward::drop`, which calls `child.kill()` (SIGKILL, `tui/src/ssh.rs:165`). Nothing waits for the `Done` replies or for ssh to drain the socket.
- **Trace:**
  1. The person presses Ctrl-] d.
  2. The `Detach` bytes sit in ssh's unread Unix-socket buffer when SIGKILL arrives, and the kernel discards them.
  3. sshd closes the channel, and the server sees EOF without a `Detach`.
  4. The client becomes an orphan and keeps its lease for 30 s, which contradicts the fragment's "detaches each block before a clean exit, so its block clients release their leases at once".
- **Not measured:** how often this happens needs a real sshd.
- **Fix:** before the shutdown, wait a bounded time (for example 1 s) for each pane's `Done` to its `Detach`, or let ssh exit on its own before killing it.
- **Regression test:** add a `relaying_ssh` plan mode that delays client-to-server bytes by about 200 ms. Detach, then have a raw client acquire the block's lease within 1 s. It should go red at head.

**3. P2: no test covers the new exit `Detach`.** Nothing in `tui/tests/lifecycle.rs` mentions `Detach`, so removing `main.rs:508-512` turns no test red.
- **Fix:** add a `real_server()` TUI test: detach, then a raw client gets the lease at once. This can share setup with finding 2's ssh variant.

**4. P2: the change fragment and the DECISIONS row claim more than the change delivers.** *Source-traced.*
- **Claim:** `changes/2026-10-30-mux-reconnect-grace.md` says "a reconnect that gives up midway can still resume".
- **What happens:** `take_over` turns any block-connection failure after the control takeover into `Missed::Broken` (`main.rs:808, 823-825`), and that ends the client.
- **Trace:** with `relaying_ssh(…, &["relay", "trickle 1"])`, the first block's Welcome trickles in, `HANDSHAKE` runs out, and the client exits with "reconnecting: …" instead of retrying. Only a lost *control* answer is recovered.
- **Fix:** narrow the text, or make block failures retryable and test it with the `trickle 1` variant of `a_trickling_answer_is_given_up_in_time`.

### Design questions (for the owner)

- **D1: the confirmed token is copied forward across takeovers instead of being the token just presented.** (*Executed.*) This follows the DECISIONS row literally ("the last one it confirmed (by sending a request after that Welcome)"), so it is not a finding. Probe at head:
  1. Takeover 1 presents T1 and gets T2.
  2. The client sends nothing on that connection, and the path dies.
  3. Takeover 2 presents T2 (accepted) and gets T3, but that Welcome is lost.
  4. A retry with T2, the only token the client holds, is **refused**.
  5. Meanwhile T1, from two rotations back, is still **accepted**.

  The TUI can't reach this today: block retries end the client, and the control connection is confirmed at once by `List`. But it breaks the lossy-link invariant at the protocol level and keeps old tokens alive longer than needed. Presenting a valid token in a Hello proves the client holds it just as a request does, so setting `confirmed = takeover.token` on a successful takeover would fix both effects.
- **D2:** for a TUI that was killed, `client-disconnected` and the lease release now arrive 30 s late. This is documented, but agents waiting on either event see the delay.

### Optional improvements
- `SKILL.md` could tell agents that a recently departed `rusty-mux` may hold a lease for up to 30 s, and that they can wait for `lease-changed` or use `disconnect-client`.
- `without_the_feature_a_client_goes_with_its_connection` checks `list` every 20 ms; waiting for the `client-disconnected` event would be cleaner.
- `Tokens` derives `Debug`; a redacting `Debug` would stop a future log line from printing tokens.
- `a_client_that_detached_before_leaving_holds_no_lease` and `without_the_feature_…` would pass at base too. They guard against breaking the new grace, not the fix itself.

### Checks run
All checks ran against the head tree or scratch copies, with build output in `$TMPDIR` and no changes to the reviewed tree.

| Check | Result |
|---|---|
| `cargo test -p rusty_mux_server` (lib) | 50 passed, 1 failed (`a_client_of_another_user_is_refused`) |
| `cargo test -p rusty_mux_tui` (lib) | 30 passed, 1 failed (`real_ssh_reads_one_owned_forward_of_the_exact_paths`) |
| `cargo test -p rusty_mux_ctl` (lib) | 63 passed, 1 failed (`the_library_refuses_bridge_without_connecting`) |
| Same three lib suites at base | The same three tests fail |
| Integration tests, all three crates (`--no-fail-fast`) | Every test fails at `bind` |
| `cargo clippy -p rusty_mux_server -p rusty_mux_tui -p rusty_mux_ctl --all-targets -D warnings` | Clean |
| `python3 .github/scripts/changes.py check` | 541 fragments ok |
| Two `State`-level probes, head vs base | Results quoted in finding 1 and D1 |

The three lib failures are not caused by this PR. Two come from the sandbox refusing `socket()`/`bind()` (EPERM). The third is this machine's OpenSSH rejecting the escaped `-L` spec, and that code is unchanged here.

### Validation gaps
- **No integration tests ran.** The sandbox refuses `socket(AF_UNIX)`; only `socketpair` works. So I didn't see any of the PR's new `takeover.rs` tests or the `lifecycle.rs` change run, at head or at base, and I'm not calling any of them passing. From the source, `a_client_whose_connection_ends_is_kept_for_a_reconnect` and `a_takeover_whose_welcome_was_lost_…` should be red at base. To settle it, run `cargo test -p rusty_mux_server --test takeover` and `-p rusty_mux_tui --test lifecycle` at both SHAs outside the sandbox.
- **Finding 2 needs a real sshd** to measure how often the race hits.
- **Windows was not run.**

### Verdict: changes required
Findings 1–4 block the merge.