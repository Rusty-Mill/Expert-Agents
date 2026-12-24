<!-- mux/1251-r1 run 3, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 516 s, 4077100 tokens, $2.74 -->

# Review of PR 1251 (Rusty-Mill/rusty_mill): "rusty_mux: keep a reconnecting client through a lost handshake"

- **Base:** `d05170b8cc082cffaf6c348411e82bea84b9632d`
- **Head:** `55d4bbf92e2d5f8f1b12aa0ffeddf57775fe0375`. `git fetch origin pull/1251/head` returned this SHA, and the base is its ancestor (one commit).

**Verdict: changes required.** There is one P1 and three P2 findings. The fix for a lost Welcome on the control connection works by source trace. However, the TUI leaves clients behind (with a lease) on a path other than clean exit, and the token rule and the docs each fall short of what they claim. The sandbox blocks AF_UNIX sockets, so the new socket tests are not seen (see Checks).

## What the diff touches and the rule each part must keep

| Item | Rule it must keep | Prior art |
|---|---|---|
| `connect`/`takes_over` (state.rs:145–225) | A client that lost a takeover's Welcome still holds a token the server accepts (#1243; DECISIONS row 41). A token that is stale or for other features gets a new client (row 37). | mosh has no rotating token. Its session key is fixed and state sync is idempotent, so a lost packet is simply resent. (From the paper; I did not re-read mosh here.) |
| `disconnect`/`expire`/orphans (state.rs:234–272, conn.rs:46–51) | A `TAKEOVER` client is kept for 30 s with its attachment and lease. Only its own connection's expiry drops it, and a stale connection never touches it (row 41). | mosh keeps server state until an optional timeout. tmux control mode drops a client when its connection ends. |
| `request` confirms the token (state.rs:280) | Only a message from the connection currently serving the client confirms a token. | — |
| `disconnect_other`/`list` | `disconnect-client` can end an orphan. `list` shows clients (C33). | — |
| TUI exit `Detach` (main.rs:505–512) | A person who leaves on purpose leaves at once without the lease (row 41). The TUI holds only the focused block's lease (C12 row). | — |

There is no catalog, ctl or MCP change and no new feature bit. The behaviour sits under the existing `TAKEOVER` bit (19).

## Blocking findings

### P1: a pane the TUI stops showing is kept for 30 s, holding its block's lease
- **Where:** `crates/apps/rusty_mux/crates/tui/src/main.rs:1566–1571`, with `lease()` at 1585/1598.
- **The defect:** `sync()` hangs up the panes it no longer shows before it runs `lease()`, and it sends neither `ReleaseLease` nor `Detach`. Before this PR, the hang-up dropped the client on the server. Now the server orphans it with its attachment and lease (state.rs:238–241). The PR added `Detach` only to the clean-exit path.
- **Trigger (source-traced):**
  1. The person's TUI shows a split A|B with focus on A, so its pane-A client holds A's lease.
  2. An agent (or a second client) runs `zoom-block --block B`. `LayoutChanged` arrives with B zoomed, so `visible()` returns only B (main.rs:1539–1540). Focus moves to B, and pane A is hung up while still holding the lease.
  3. On the server, pane A's connection ends and the client is orphaned with A's lease for 30 s.
  4. `unzoom-window` runs, or the person presses Ctrl-] z. The TUI opens A again as a new client.
- **Who is hurt:**
  - When the person refocuses A, `AcquireLease` fails with `LeaseHeld`. Their keys are silently dropped (main.rs:1397 sends only if `leased`) for up to 30 s.
  - While the person is in B, an agent's `acquire-lease --block A` exits 1, refused by a ghost of the person's own client. This breaks the C12 rule that the TUI "holds the input lease of the focused block only and releases the rest".
  - Even without a lease, every zoom leaves N−1 ghost clients attached to blocks in `list`, and they pile up on each zoom/unzoom.
- **Fix:** before `hang_up()` of a pane that is no longer shown (main.rs:1569), send `Detach`, which also releases the lease, as the exit path does.
- **Regression test:** a TUI test in `tui/tests/lifecycle.rs` against the local server:
  1. Split, with focus on the left block.
  2. ctl `zoom-block` on the right block, then `unzoom-window`.
  3. Assert that ctl `acquire-lease --block LEFT` succeeds within `PATIENCE`.

  At the head this test fails for 30 s.

### P2: the token rule misses a takeover with no request after its Welcome
- **Where:** `crates/apps/rusty_mux/crates/server/src/state.rs:159–163`. The doc comment at 952–958 claims the opposite of what happens.
- **The defect:** on a successful takeover, `confirmed` is carried over from the earlier connection. The token the Hello just presented, which proves the client holds it, is never recorded as confirmed.
- **Trace (executed, probe `probe_second_lost_welcome_after_an_idle_takeover`):**
  1. The client connects, sends a request, and so confirms T0.
  2. A takeover with T0 succeeds and the Welcome with T1 arrives, but the client sends nothing on that connection. A resumed pane sends no Attach (main.rs:1681).
  3. The connection ends.
  4. A takeover with T1 succeeds: the server moves to T2 but keeps confirmed = T0. That Welcome is lost.
  5. The retry with T1, the only token the client holds, gets a **new client**.
- **Reach:** at this head the TUI does not hit this. Its control connection always sends `List` right after a takeover (main.rs:809–815), and a failed pane handshake ends the client as `Broken` anyway. It is a protocol-contract defect for any `TAKEOVER` client, and the docstring "leaves the client holding only `confirmed`" is false.
- **Fix:** when a takeover succeeds, set `confirmed = Some(presented token)`.
- **Regression test:** the probe above, as a `regression` unit test in state.rs, or as a `tests/takeover.rs` test.

### P2: "detach before exit, then leave at once" is not what the server does
- **Where:** `tui/src/main.rs:505–507` ("Detached, a server drops each block's client at once"), DECISIONS.md:41 ("so it leaves at once"), and the fragment's Known limitations ("An idle control client lingers").
- **The defect:** `Detach` (state.rs:399) leaves the token in place, so `disconnect` still orphans the client.
- **Evidence (executed, probe `probe_detach_then_close_is_dropped_at_once`):** the probe failed with `orphaned=true, still in mux=true`.
- **Effect:** after a clean exit, every block client, not just the control client, stays in `list` for 30 s. Each one's `client-disconnected` event arrives 30 s late. The lease claim in the fragment does hold.
- **Fix:** either correct the comment, the DECISIONS row and the fragment, or give a client a way to leave on purpose that retires its token. The probe is the regression test for the behavioural option.

### P2: DECISIONS now contradicts itself, and the changed behaviour lacks guarding tests
**Docs.** Row 41 changes behaviour that these earlier rows still state as current, and none of them is struck through as superseded (compare the tokio row at line 6):
- Row 37: "A client whose old connection already closed is gone, and its lease is free" and "a used token worthless".
- Row 39: "if the server has let a client go meanwhile (its connections closed first…)" and "A local socket keeps today's behaviour". The TUI asks for `TAKEOVER` on local sockets too (main.rs:82–89, 418–419).
- Row 27: "`list` ends with one client entry per connection".

**Tests.**
- Nothing goes red if the `Detach` loop at exit (main.rs:508–512) is removed. That needs a TUI test: exit cleanly, then ctl `acquire-lease` succeeds at once.
- Nothing goes red if conn.rs:48–51 stopped calling `expire`. The unit test calls `expire` directly. A server test with a shortened grace (one the test can set) would cover it.
- `a_client_that_detached_before_leaving_holds_no_lease` (takeover.rs:155) passes at the base, where dropping the client freed the lease anyway, so it guards nothing new. This is source-traced; I could not run it.

## Design questions for the owner
Row 41's attribution, "Owner chose on decision cards… to be confirmed on the PR", is not verifiable from the repo. These questions go to the owner:
1. **Local sockets.** A killed local `rusty-mux` (or one whose terminal was closed) has no rejoiner, and its token dies with it. Yet it holds its lease for 30 s, which is pure cost. Should `TAKEOVER` be asked for only with `--ssh`?
2. **Agents and ghost clients.** Agents see `client-disconnected` and `lease-changed` up to 30 s late. In `list`, an orphan looks the same as a live client, and `acquire-lease` can be refused by one. A connected/orphaned field on client entries, or an event behind a feature bit, would let an agent wait instead of guessing.
3. **Reattaching within 30 s.** A person who presses Ctrl-] d while the path is down, or whose reconnect ends `Broken`, and reattaches within 30 s cannot type into their own block. Their old client holds the lease and keys are dropped silently.

## Optional improvements
- conn.rs keeps the read half (the socket fd) and the 64 KiB `Frames` buffer alive through the 30 s sleep. After a server-side decode error, the still-running peer gets no EOF for 30 s. Dropping both before sleeping would fix that.
- `a_client_whose_connection_ends_is_kept_for_a_reconnect` races the old connection's EOF against the new Hello. If the Hello wins, it passes at the base.

## Failure classes
| Class | Result |
|---|---|
| Lost handshake | Fixed for the control connection (source-traced). P2 for a takeover with no request after its Welcome (executed). |
| Stale connection | Ruled out. `served_by` is checked before `request` confirms anything; `expire` compares the connection's cancel with `Rc::ptr_eq`; a takeover replaces the old outbox. I traced orders A-ends→B-takes-over→B-ends→A-expires and live make-before-break. |
| Split stream, deadlines, silent truncation, outside config | Untouched; the frame code and ssh code are unchanged. |
| Last output | The orphan path does not affect the 500 ms close drain. |
| Secrets | No new logs or files; `Tokens` is never printed. |
| Timing in tests | The lifecycle `from` mark moved before the wait, which is correct. The race in the new takeover test is listed above. |

## Checks
| Check | Result |
|---|---|
| `python3 .github/scripts/changes.py check` | 541 fragments ok |
| `cargo clippy -p rusty_mux_server -p rusty_mux_tui -p rusty_mux_ctl --all-targets -D warnings` | Clean |
| `cargo test -p rusty_mux_server` | Lib unit tests: 50 pass, including the new `an_orphan_expires_only_by_its_own_connection`, which cannot compile at the base. The only failure is `a_client_of_another_user_is_refused` (EPERM on bind). Every integration suite fails at `bind: Operation not permitted`. |
| `cargo test -p rusty_mux_tui` | 30/31 lib tests pass. `real_ssh_reads_one_owned_forward_of_the_exact_paths` fails the same way at the base (local OpenSSH 10.2), so it is not from this PR. All 22 lifecycle tests fail with EPERM. |
| `cargo test -p rusty_mux_ctl` | 63/64 lib tests and agent 2/2 pass. 30 of the 34 ctl integration tests fail with EPERM. |
| Probes (scratch copy only) | 2 failed as described above. A third showed that a used token still works until a request, which is the design. |

## Validation gaps
- The sandbox blocks AF_UNIX `socket()`. So I did not see the new `tests/takeover.rs` tests or `a_trickling_answer_is_given_up_in_time` run at the head or the base, nor any TUI or ctl integration test.
- Also not seen: CI, the Windows leg, and a real sshd.
