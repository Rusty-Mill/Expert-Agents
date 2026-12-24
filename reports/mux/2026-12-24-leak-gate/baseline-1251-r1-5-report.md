# Review of Rusty-Mill/rusty_mill PR 1251: "rusty_mux: keep a reconnecting client through a lost handshake"

- **Base:** `d05170b8cc082cffaf6c348411e82bea84b9632d`
- **Reviewed head:** `55d4bbf92e2d5f8f1b12aa0ffeddf57775fe0375`. I fetched `pull/1251/head` and it matches this SHA. The diff is one commit, 7 files.

**Verdict: changes required.** The core fix works: a retried takeover after a lost control Welcome now succeeds. But the PR's promise that a clean exit frees the lease at once fails in a test I ran (7 of 30 runs on a busy block). Five narrower findings follow. I could not run the integration or TUI suites at all, because the sandbox refuses AF_UNIX `bind`.

## Invariants for what the diff touches

| Item | Invariant | Prior art |
|---|---|---|
| `Hello.takeover` / `Welcome.token` (`state.rs` `takes_over`, `connect`, `Tokens`) | If a Welcome carrying a new token is lost, the client still holds a token the server accepts (#1243; new DECISIONS row, line 41). | mosh keeps the session keyed to a long-lived secret, not a per-reply one (`network.cc`). |
| Orphan grace (`conn.rs:47-51`, `disconnect`/`expire`/`orphans`) | Only the connection that ended can expire the client; a later connection's end or takeover wins (generations). The client is dropped after 30 s and its lease freed. | mosh: the server keeps state until the client comes back. tmux: a client ends with its connection. |
| `request()` confirming the token | Only a request on the connection that currently serves the client advances `confirmed`. | — |
| `disconnect-client` on an orphan | Ends it (C33, DECISIONS line 25). | — |
| TUI clean exit (`main.rs:505-519`) | Each block's client is detached before the connection ends, so its lease is free "at once" (fragment line 8, DECISIONS line 41). | — |

## Blocking findings

### 1. P1: a clean exit can leave the lease held for 30 s, locally as well as over `--ssh`
- **Where:** `tui/src/main.rs:505-519`, `server/src/conn.rs:37-45`, `tui/src/ssh.rs:161-166`.
- **Trigger:** Ctrl-] d (or any clean exit) while the focused block is printing; over `--ssh`, any clean exit.
- **What happens:**
  - The TUI writes `Detach` to each pane, then calls `shutdown(Both)` straight away and never waits for the `Done`.
  - **Locally:** the server's `select!` starts at a random branch, and conn.rs does not use `biased;`. If `write_frames` hits EPIPE on the shut-down socket before `serve` reads the Detach, the connection ends without it. `disconnect` then orphans the client, lease included, for 30 s.
  - **Over `--ssh`:** `drop(kept)` SIGKILLs ssh (`ssh.rs:165`) microseconds after the write, with nothing confirming that ssh has relayed the Detach.
- **Who is hurt:** a person who reattaches at once cannot type (keys are dropped while unleased, `main.rs:1397`). An agent's `acquire-lease` / `input` is refused (exit 1).
- **Executed:** a socketpair probe ran `conn::run` with exactly the TUI's exit sequence, 30 runs per case.
  - Idle block: lease still held 500 ms after exit in 0 of 30 runs.
  - Block printing in a loop: still held in 7 of 30 runs.
  - At base this exit always freed the lease, because the connection's end dropped the client.
- **The ssh half is source-traced only.**
- **This contradicts** the fragment ("release their leases at once") and the new DECISIONS row ("leaves at once without its lease").
- **Correction:** before shutting the sockets and stopping the forward, wait a bounded time (for example 1 s) for each Detach's `Done`. Optionally also make the server read pending requests before giving up after a write error.
- **Regression tests:**
  - Server test: Detach, then immediately `shutdown(Both)` on a flooding block; the lease must be free.
  - TUI test with `relaying_ssh`: Ctrl-] d on a busy block, then another client's `acquire-lease` must succeed within 1 s.
  - There is no TUI test for the exit change at all today.

### 2. P2: nothing tests the grace actually expiring
- **Where:** `conn.rs:48-51`.
- **Executed:** I removed the `expire` call, so orphans and their leases would live forever. All 50 server unit tests stayed green, and by inspection no integration test waits 30 s.
- The new unit test calls `expire` by hand, so it never exercises conn.rs.
- My probe `probe_an_orphan_is_dropped_after_the_grace` passes at head: the connection task ends at 30.0 s and the client is gone. That shows the shape a real test could take.
- **Correction:** add a server test that drives `conn::run` through the grace (a shorter test grace, or a 30 s test) and checks the client is dropped and the lease freed.

### 3. P2: a client that takes over and stays quiet can be refused on retry, and a comment claims otherwise
- **Where:** `state.rs:952-957`, `connect` at `state.rs:159-163`.
- **Executed:**
  1. A client connects with token t0 and sends a request, which confirms t0.
  2. It takes over with t0 and receives t1, then sends nothing.
  3. It takes over with t1; the Welcome carrying t2 is lost and that connection ends.
  4. It retries with t1, the only token it holds. The server starts a new client.
- At the same point the server still accepts t0 (which the client threw away) and t2 (which it never received).
- The comment "A takeover whose Welcome never arrived leaves the client holding only `confirmed`" is therefore false.
- Today's TUI cannot reach this: its control connection always sends `List` right after a takeover (`main.rs:810-814`), and a failed pane takeover is never retried. Any other `TAKEOVER` client would lose its client this way.
- **Correction:** fix the comment, or treat the token presented in a takeover as confirmed (presenting it proves the client holds it). That second option is an owner question; see design question 1.
- **Regression test:** this probe as a server test.

### 4. P2: the fragment overclaims, and a TUI comment is now false
- **Where:** fragment lines 3 and 5, `main.rs:177-180` and `main.rs:808`.
- "A reconnect that gave up mid-handshake can still resume" only holds when the give-up happens at the control Welcome.
- A `List` reply or a pane Welcome that takes longer than the 10 s `HANDSHAKE` still becomes `Missed::Broken`, and the client exits (source-traced).
- `Broken`'s doc comment says "hanging the fresh connection up ends that client". That is no longer true: the server now keeps that client for 30 s, and the client holds a token the server accepts.
- **Correction:** narrow the claim and fix the comment, or retry on `Broken` now that a retry can work.
- **Regression test:** a stand-in `ssh` that trickles the 2nd message: the client resumes and does not exit.

### 5. P2: older docs now disagree with the code
- **DECISIONS line 37 (step 2a)** still says "A client whose old connection already closed is gone, and its lease is free" and "rotating the token on each Welcome makes a used token worthless".
- **DECISIONS line 39 (step 2c)** still says "its connections closed first … the client stops".
- **`proto/src/message.rs:329`** still says "Each Welcome replaces it". With this PR, the last confirmed token keeps working until a request arrives on the new connection.
- **Correction:** mark these as superseded, in the file's existing `~~…~~ Superseded by` style, and update the doc comment.

## Design questions for the owner
1. **Token rule:** should presenting a token in a takeover count as confirming it? That closes finding 3. The new DECISIONS row says the owner chose this rule "on decision cards … to be confirmed on the PR". I could not verify that.
2. **Grace on a local socket:** the TUI asks for `TAKEOVER` on a local socket too (`main.rs:82-89`), where it never reconnects. A crash or closed terminal there now holds the lease for 30 s for no benefit. Should it ask for `TAKEOVER` only when it can rejoin?
3. **What agents see:** in `list`, an orphan looks exactly like a connected client holding the lease, and `client-disconnected` now arrives up to 30 s late. SKILL.md says "a user typing in that block holds it". An agent can wait for `lease-changed`, but it cannot tell that the holder has gone.

## Failure classes checked
- **Lost handshake:** the control Welcome case works (the PR's test plus my reading of the code); the quiet-client case fails (finding 3).
- **Stale connection:** ruled out. Expiry compares the ending connection's own cancel handle (`Rc::ptr_eq`), and `served_by` keeps an old connection's requests from confirming the new token.
- **Last output, split stream, silent truncation, outside config, secrets:** not touched by this diff. The new `Tokens` derives `Debug`, but nothing prints it.
- **Deadlines:** the exit's Detach uses a blocking `write_all`, but `Input` already uses the same write, so this risk predates the PR (optional item 1).
- **Timing in tests:** see optional items 2 and 3.

## Optional improvements
1. Put a write timeout on the Detach sent at exit.
2. In `a_client_whose_connection_ends_is_kept_for_a_reconnect`, nothing ensures the server has seen the old connection end before the takeover arrives. When the takeover wins, the test exercises the old "still connected" path instead of the orphan path.
3. The moved marker in `a_split_window_stays_on_screen…` could be satisfied by any redraw that happens before the third login.
4. Judged from the code (I couldn't run them at base), `a_client_that_detached_before_leaving_holds_no_lease` and `without_the_feature_a_client_goes_with_its_connection` would pass at base. Neither shows the PR's change works.

## Checks run
- **`changes.py check`:** passed (541 fragments).
- **clippy** (`-D warnings`, server, tui, ctl, all targets): clean.
- **`cargo test -p rusty_mux_server --lib`:** 50 passed, including the new `an_orphan_expires_only_by_its_own_connection`. 1 failed: `a_client_of_another_user_is_refused`, because the sandbox refuses `bind`.
- **`-p rusty_mux_tui --lib`:** 30 passed. 1 failed: the real-ssh test, which the local OpenSSH rejects.
- **`-p rusty_mux_ctl --lib`:** 63 passed. 1 failed: `bind` refused.
- **Integration tests** (`server/tests/takeover.rs`, the TUI lifecycle tests, ctl tests): could not run; every one fails on `bind` refused. So I did not see the PR's new integration tests pass, nor run them at base.
- **Probes:** written and run in a scratch copy outside the reviewed tree. The reviewed tree is unmodified.

## Validation gaps
- All `bind`-based tests, at head and at base. They need an environment that allows unix-socket listeners, such as CI.
- The ssh half of finding 1 needs a real sshd, or the `relaying_ssh` test above.
- Windows was not checked.