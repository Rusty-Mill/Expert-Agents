I found two blocking regressions and some doc and coverage problems, so the verdict is **changes required**. Both regressions are traced through the source but not executed: the sandbox blocks unix sockets, so no server-socket or TUI lifecycle test could run, including the probe I wrote.

# Review: Rusty-Mill/rusty_mill PR #1251, "rusty_mux: keep a reconnecting client through a lost handshake"

- **Base:** `d05170b8cc082cffaf6c348411e82bea84b9632d`
- **Head:** `55d4bbf92e2d5f8f1b12aa0ffeddf57775fe0375`. I fetched `pull/1251/head` and the FETCH_HEAD matched; one commit.

## Invariants I checked

| Item | Invariant | Source | Holds? |
|---|---|---|---|
| `Hello{takeover}` / `Welcome{token}` | If a Welcome that rotates the token is lost, the client keeps a token the server accepts, and its lease comes back. | #1243/#1251 class; new DECISIONS row | For the control connection, yes. The client sends nothing before Welcome (`main.rs:418-430`, `792-804`), so "a request proves the Welcome arrived" holds for this client. |
| Orphan state (`orphans`, `expire`) | Only the connection that ended can expire the orphan; a later takeover or connection is not affected. | `state.rs:250-260` | Yes. The `Rc::ptr_eq` check on the cancel handle covers every order of B ending, C taking over and C ending. |
| `Disconnect` (C33) | Still ends a client, including an orphan; ending a live client never creates an orphan (`served_by` is false). | `state.rs:519-528` | Yes. |
| Budget eviction | Evicted clients leave every map; no orphan. | `conn.rs:47` → `served_by` | Yes. |
| "A client that means to leave detaches first" | Every path where the TUI stops using a block's client releases what it holds. | New DECISIONS row | **No** (findings 1 and 2). |
| Agent contract | ctl and MCP never ask for `TAKEOVER` (grep: only `tui/src/main.rs:86,89`). | `CATALOG` | No catalog method, feature bit or exit code changes. |

Prior art, from memory (not fetched): mosh keeps the session as long as the server lives and never rotates the session key. tmux frees a client as soon as it detaches or hits EOF. Neither has a lease that outlives a hidden view.

## Blocking findings

### 1. P1: a pane the TUI stops showing now keeps its block's input lease for 30 s
- **Where:** `tui/src/main.rs:1566-1571` (`sync` hangs up hidden panes) together with `server/src/state.rs:238-241` (any client with a token becomes an orphan).
- **Trigger:** the focused block is hidden while it holds the lease. This works on a local socket too, because `PANE` always asks for `TAKEOVER` (`main.rs:89`).
- **Trace (source-traced):**
  1. A person has blocks A and B side by side, focus on A. The pane client for A holds A's lease.
  2. An agent runs `rusty-mux-ctl zoom-block B` (catalog `zoom-block`, `schema.rs:741`), and the server emits `LayoutChanged{zoomed: B}`.
  3. `relayout` finds nothing leaving (a zoom keeps both blocks in the layout) → `settle` → `sync`. A is no longer visible, so its pane is removed and `hang_up()` is called. No `ReleaseLease` and no `Detach` is sent; `lease()` only runs afterwards, over the remaining panes.
  4. The server sees EOF, and `disconnect()` keeps the client as an orphan, still attached and still holding A's lease, for 30 s.
  5. The agent's `send-keys` to A is refused because the lease is held. If the person unzooms within 30 s, the TUI opens A as a new client, `AcquireLease` fails, and keys typed into A go nowhere until the grace ends.
- **At base:** the hang-up dropped the client and freed the lease at once.
- **Who is hurt:** the person at the terminal and any agent. This contradicts the `lease()` comment ("other clients and agents may type into the blocks not in focus") and the new decision row's "a client that means to leave detaches first".
- **Fix:** before hanging up a pane in `sync` (and in `drained` for blocks leaving the layout), send `Detach`, or `ReleaseLease` then `Detach`.
- **Regression test:** a TUI test on `real_server()` with two blocks. Zoom the unfocused block through a second protocol client, then check that `Entry::Block{holder}` for the first block is `None` within PATIENCE, well short of 30 s.

### 2. P1: over `--ssh`, the new `Detach` on clean exit races a SIGKILL of the forward
- **Where:** `tui/src/main.rs:505-512`. The PR's comment there ("Shutting the socket below still delivers this first") is true only for the local hop.
- **Exit order:** `Pane::send(Detach)` (a blocking write into ssh's local socket) → `shutdown` → `drop(app)` → the rejoiner thread is joined → `SshPath` drops → `Forward::drop` → `child.kill()`, a SIGKILL (`ssh.rs:165`).
- **What can lose it:** nothing waits for the `Done` replies. If ssh hasn't read and sent the frame before the kill, it is lost. If it has, but the session is busy, Linux closes the TCP socket with unread input by sending RST and dropping the unsent data.
- **Result:** sshd closes the channel, and the server keeps the block client as an orphan with its lease for 30 s.
- **Who is hurt (source-traced):** a person who presses Ctrl-] d and re-attaches right away can't type for up to 30 s, and an agent's `send-keys` is refused. This contradicts the fragment's "Changed" bullet and the decision row's "it leaves at once without its lease". Remote is the main use of this feature.
- **Fix:** after sending `Detach`, wait a bounded time (for example 1–2 s) for each `Done` before shutting down and killing ssh.
- **Regression test:** a TUI test using the stand-in `ssh` (`relaying_ssh`), which is SIGKILLed the same way. Detach, then list over a direct connection and assert no block has a holder. I wrote this probe (`probe_ssh_clean_exit`, scratch copy only), but it could not run here.

### 3. P2: docs and comments the PR leaves false
- `main.rs:505` says "a server drops each block's client at once" once detached. In fact `disconnect()` keeps any client with a token, attached or not (`state.rs:238`). So every block client, not only the control client, lingers in `list`, and its `client-disconnected` event (`ctl/src/render.rs:245`) arrives 30 s late.
  - The fragment's "Known limitations" and the new DECISIONS row name only "an idle control client".
- `main.rs:177-179` (`Missed::Broken`) still says "hanging the fresh connection up ends that client". With the grace it no longer does, yet the TUI still gives up on `Broken` (`main.rs:1159`). That leaves the server holding the clients and lease for 30 s after the TUI has said it failed.
  - So the fragment's "a reconnect that gave up mid-handshake can still resume" holds only for the control connection's Welcome, not for the `List` reply or a pane's Welcome.
- `DECISIONS.md` rows that now disagree with the code and are not marked superseded:
  - Row 2026-10-29 step 2a: "A client whose old connection already closed is gone, and its lease is free", and "rotating the token … makes a used token worthless".
  - Row 2c: "A local socket keeps today's behaviour". Local TUI clients now get the grace too.
- `proto/src/message.rs:328-329` says "Each Welcome replaces it" (the token); the confirmed token now stays valid.
- **Fix:** amend these texts, and either make `Broken` after a takeover retryable or state why not. These are doc-only, so a doc test isn't needed; the `Broken` behaviour needs a TUI test in which a pane's Welcome trickles.

### 4. P2: changed behaviour with no test that goes red without it
- **TUI `Detach` on exit:** no test. It belongs in a TUI lifecycle test, local and stand-in ssh, as in finding 2.
- **`disconnect_other` accepting orphans** (`state.rs:523`): no test. This is the escape hatch the decision row relies on (C33). It belongs in `server/tests/labels.rs`: a `TAKEOVER` client attaches, takes the lease and drops; a second client sends `Disconnect` and gets `Done`, then the lease is free and `ClientDisconnected` arrives.
- **Tests that guard nothing at base, or only by scheduler order:**
  - `a_client_that_detached_before_leaving_holds_no_lease` and `without_the_feature_a_client_goes_with_its_connection` pass at base by construction.
  - `a_client_whose_connection_ends_is_kept_for_a_reconnect` calls `drop(old)` and then takes over at once. If the server reads the new Hello before the old EOF, it is an ordinary live takeover, which passes at base too.
  - **Fix:** add a deterministic unit test in `state.rs`: `connect` with `TAKEOVER`, `request` (confirms the token), `disconnect` (orphan), `connect` with the token → same id, lease and attachment kept.

## Design questions (for the owner, not findings)
- **Grace vs. retry schedule:** the 30 s grace is shorter than the retry schedule (2, 4, 8, 16, then 30 s). A trickled handshake followed by an outage of more than ~30 s still ends with "the server let this client go". A silent outage with no handshake keeps the client as long as its old connection is open.
- **Killed TUI:** a killed TUI blocks others from the block for 30 s, and the skill tells agents "a user typing in that block holds it" (`SKILL.md:59`). An agent can't tell an orphan from a person. The new decision row records this as the owner's choice "to be confirmed on the PR", and I could not verify that confirmation.

## Optional improvements
- Show orphans in `Entry::Client` (for example a `kept_until`) so agents can tell them from connected clients.

## Checks run (in a scratch copy at head; `CARGO_TARGET_DIR` and `TMPDIR` under `/tmp/claude/r`)

| Check | Result |
|---|---|
| `cargo test -p rusty_mux_server --no-fail-fast` | Unit tests: 50 passed, including the new `an_orphan_expires_only_by_its_own_connection`; 1 failed (`a_client_of_another_user_is_refused`, EPERM). All integration binaries (events, inspect, labels, layout, lifecycle, phase1, takeover) fail at `bind`: Operation not permitted. |
| `cargo test -p rusty_mux_tui` | Lib tests: 31 passed. The `rusty-mux` binary's own unit tests stopped at the first failure (keylog, win32, all EPERM), so later binaries did not run. `lifecycle`: 0 of 22 (all EPERM). |
| `cargo test -p rusty_mux_ctl --no-fail-fast` | Lib tests 63/64 (1 EPERM), agent tests 2/2, `ctl.rs` tests 4/34 (30 EPERM). |
| `cargo clippy --all-targets -D warnings` (three packages) | Clean. |
| `python3 .github/scripts/changes.py check` | 541 fragments ok. |

## Validation gaps
- **Socket tests:** the sandbox forbids `AF_UNIX` sockets (even `socket()` returns EPERM), so no server-socket or TUI lifecycle test ran, at head or base. That includes every new takeover test, my probes for findings 1 and 2, and the two tests the PR says it fixes (`a_trickling_answer_is_given_up_in_time`, `a_split_window_stays_on_screen_while_the_path_is_down`).
  - Settle it by running the three test commands above outside the sandbox at head and base, plus the two probe tests.
- **What each new test does at base (from the source, not run):**
  - `an_orphan_expires_…` doesn't compile at base.
  - `a_takeover_whose_welcome_was_lost…` fails at base.
  - `…kept_for_a_reconnect` fails at base unless the server happens to read the new Hello first.
  - The other two pass at base.
- **Real sshd:** whether finding 2 happens with a real OpenSSH forward. Settle it by detaching from a busy block over `--ssh` and immediately running `rusty-mux-ctl list` on the server to see whether the block still has a holder.
- **Windows:** not applicable (`--ssh` is Unix only).
- **CI:** I did not see CI results for this head.

## Verdict
**Changes required.**