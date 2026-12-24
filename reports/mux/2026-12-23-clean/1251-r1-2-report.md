<!-- mux/1251-r1 run 2, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 421 s, 2640758 tokens, $2.01 -->

# Review of Rusty-Mill/rusty_mill PR 1251: "rusty_mux: keep a reconnecting client through a lost handshake"

Two P1 lease bugs and two P2 gaps block this PR, so the verdict is **changes required**. The main fix is sound: a reconnect that gives up mid-handshake can now resume. But the 30 s grace leaves a person's next session unable to type, and the "detach before a clean exit" fix doesn't reliably work.

- **Base:** `d05170b8cc082cffaf6c348411e82bea84b9632d`
- **Head reviewed:** `55d4bbf92e2d5f8f1b12aa0ffeddf57775fe0375`. I fetched `pull/1251/head` and it matches. There is one commit, `55d4bbf92`.

## Invariants checked (step 1)

| Touched item | Invariant | Holds? |
|---|---|---|
| `Hello{takeover}` → `Welcome{token}` (`State::connect`/`takes_over`) | If the Welcome is lost, the token the client still holds keeps working (#1243). A replaced connection cannot advance token state. mosh does the same: it keeps the session and accepts whatever state the client last acknowledged. | **Yes.** Proof of receipt is a request after the Welcome. Requests on a replaced connection are blocked by `served_by` at `conn.rs:62`, before `State::request`. The TUI never sends a request before reading the Welcome (`main.rs:792-804`, `865-871`). |
| `disconnect`/`expire` (orphan generations) | Only the connection that orphaned a client can expire it. | **Yes.** `Rc::ptr_eq` at `state.rs:250-257`. A takeover, a second orphaning, or `disconnect-client` on an orphan all make the older expiry do nothing. |
| `Detach` on clean exit (`main.rs:505-513`) | Once the person leaves, no client of theirs holds a lease (new DECISIONS row). | **No:** findings 1 and 2. |
| `list` and `client-disconnected` | C33 (`DECISIONS.md:27`): "one client entry per connection". | Changed by this PR, see finding 3. |
| ctl and MCP | Unchanged. Neither negotiates `TAKEOVER`; only `tui/src/main.rs:86,89` does. So short ctl runs never leave a client behind. | **Yes.** |

## Blocking findings

### 1. P1: A new `rusty-mux` started within 30 s of an unclean exit can't type until the person resizes or changes focus

- **Where:** `tui/src/main.rs:1597-1613` (`lease()`), `main.rs:985-991` (a refused lease just sets `leased = false`) and `main.rs:1397` (keys are dropped silently without the lease). It's made reachable by `server/src/state.rs:238-241`.
- **Trigger:** the person's `rusty-mux` ends without detaching, then they run it again within 30 s. Ways to get there:
  - it was killed, or its terminal was closed;
  - a reconnect ended as `Missed::Broken`. `lost` is still set then, so no Detach is sent (`main.rs:509`);
  - Ctrl-] d while the path was down;
  - the race in finding 2.
- **Trace:** the first session's block client A holds the lease. Its connection ends and A becomes an orphan, keeping the lease. The new session's fresh client B attaches; `sync()` calls `lease()` and sends `AcquireLease`. The server answers `Failed(LeaseHeld)`, so `leased = false` and every key is dropped at `main.rs:1397` with no sign on screen. After 30 s, `expire` frees the lease but grants it to no one. The TUI ignores `LeaseChanged` and asks again only on a resize, a rejoin, a layout change or a focus key (`main.rs:1114,1306,1372,1411,1450`). In a one-block window, nothing makes it ask again, so the person types into a dead block indefinitely.
- **Evidence:** the server half is *executed*. A scratch unit probe showed `acquire_lease(B)` returning `Err(LeaseHeld{holder: A})` while A was orphaned, and the lease holder becoming `None` after `expire` with nothing re-granted. The TUI half is *source-traced*.
- **Who is hurt:** the person at the terminal. Before this PR, A was dropped when its connection ended, so this didn't happen.
- **Doc impact:** the change fragment's "Known limitations" says such a client "keeps its lease for up to 30 s". For the TUI it is effectively unbounded.
- **Fix:** have the TUI ask for the focused block's lease again when it is refused, either on `LeaseChanged{holder: None}` for that block or on a timer. Tell the person while input is blocked.
- **Regression test:** a TUI test in `tui/tests/lifecycle.rs` using `relaying_ssh`. Start `rusty-mux`, SIGKILL it, start a second one at once, then `type_until(b"echo two-$((1+1))\r", b"two-2")` within `ORPHAN_GRACE + PATIENCE`. It is red at head.

### 2. P1: The Detach sent before a clean exit can be lost, so the lease stays held for 30 s

- **Where:** `tui/src/main.rs:510-515` against `server/src/conn.rs:37-45,74-78`.
- **Trigger:** a clean exit (Ctrl-] d, or the window closing) while the shown block is printing.
- **Trace (source-traced):**
  1. The TUI writes `Detach` on each pane, then immediately calls `shutdown(Shutdown::Both)` via `hang_up`.
  2. On a Linux AF_UNIX stream, the peer's `SHUT_RD` makes the server's next write fail with EPIPE.
  3. The server's `select!` starts each poll at a random branch (`rusty_tokio/src/macros.rs:52-54`). When `write_frames` runs first, its `write_all` fails and it returns (`conn.rs:76-77`). That ends the `select!` and drops `serve` with the `Detach` still unread in the socket buffer.
  4. `disconnect` sees a `TAKEOVER` client and makes it an orphan, lease included (`state.rs:238-241`).
- **Result:** the comment "Shutting the socket below still delivers this first" is true for the kernel, but the server need not read the Detach. The fragment's claim that block clients "release their leases at once" holds only when the server's writer is idle.
- **Who is hurt:** an agent the user asks to type into that block gets refused (exit 1, `LeaseHeld`) for 30 s after a clean exit. The person who starts again hits finding 1.
- **Fix:** have the TUI wait, with a time limit, for each Detach's `Done`, or half-close with `Shutdown::Write` and read to EOF before `shutdown(Both)`. Alternatively, make the server drain the read side to EOF before `disconnect` when only the writer failed.
- **Regression test:** a server test under `server/tests/`, repeated in a loop. Run a block that prints constantly, have a `TAKEOVER` client send `Detach` without waiting and then `shutdown(Both)`, and require a second client's `AcquireLease` to succeed well inside the 30 s grace. Add a TUI version: Ctrl-] d over a busy block, then `rusty-mux-ctl acquire-lease` succeeds at once.

### 3. P2: Docs and comments contradict the new behaviour

- **`DECISIONS.md:37`** (step 2a) still says "A client whose old connection already closed is gone, and its lease is free" and "rotating the token on each Welcome makes a used token worthless". An old token now stays valid until the next request.
- **`DECISIONS.md:39`** (step 2c) still says the server "has let a client go … (its connections closed first …)".
- **`DECISIONS.md:27`** (C33) still says `list` has "one client entry per connection". Orphans are now listed, with no connection.
- None of these rows are struck through or marked superseded, unlike the 2026-10-21 tokio row.
- **`tui/src/main.rs:178-181`:** the comment on `Missed::Broken` says "hanging the fresh connection up ends that client". It now becomes an orphan for 30 s.
- **`tui/src/main.rs:246-247`:** the `Abandoned` comment says hanging up "could … end them". That is no longer true.
- **Fix:** strike through or amend these three rows and point them at the 2026-10-30 row, and update both comments. No test is needed.

### 4. P2: Two changed behaviours have no test that fails without the change

- **(a) The TUI's detach before a clean exit (`main.rs:505-513`).** No TUI test covers it. `a_client_that_detached_before_leaving_holds_no_lease` passes at base (the client was dropped when its connection ended) and doesn't use the TUI. The test belongs in `tui/tests/lifecycle.rs`: a clean exit, then an immediate `acquire-lease` from ctl.
- **(b) The grace timer in `conn.rs:47-51`** (the `sleep(ORPHAN_GRACE)` followed by `expire`). Deleting the `expire` call would leave every `TAKEOVER` client and its lease alive forever, and every test would stay green. The unit test calls `expire` directly. Make the grace injectable (through `Config` or a test-only value), then add a server test showing the client is gone after the grace: `client-disconnected` arrives and its lease is free.

## Failure classes (step 2)

- **Lost handshake:** ruled out for the TUI. The only retry after a takeover is a lost control Welcome. It retries with T1, which is still "confirmed" (`main.rs:804`, `state.rs:159-163`). Covered by `a_takeover_whose_welcome_was_lost_can_be_retried_with_the_old_token`, which fails at base because T1 had been rotated out.
- **Stale connection:** ruled out by `served_by` (`conn.rs:62`) and by the `ptr_eq` check in `expire`.
- **Secrets:** no new logging and no new files. The weaker one-time-use of tokens only matters to same-uid peers, which the 2a row already covers.
- **Timing in tests:** the `lifecycle.rs:1214-1217` reorder fixes a real race. The `list` polling loop has a deadline. No `Notify` waits were added; the orphan map only compares `Rc<Notify>` by identity.
- **Not applicable:** split stream, deadlines, last output, silent truncation and outside config. The diff touches no stream filters, frame reads, replies or ssh arguments.

## Agent contract (step 3)

No catalog method or feature bit changed, and exit codes keep their meanings. What does change for agents is `list` and `client-disconnected` (design question 1).

## Design questions

1. A TUI client's `client-disconnected` event now arrives 30 s late, and `list` shows orphans exactly like live clients. An agent can't tell that the person has left. Should `Entry::Client` say whether the client is connected?
2. `Missed::Broken` is still fatal even though the server now keeps the client. The TUI throws away the rotated token (it only lived in the dropped `Back`), so it couldn't retry anyway. Is that intended?
3. Ctrl-] d while the path is down sends no Detach. The person's deliberate detach therefore keeps the lease for 30 s.
4. The new DECISIONS row says "to be confirmed on the PR". The owner still needs to confirm it there.

## Optional improvement

`a_client_whose_connection_ends_is_kept_for_a_reconnect` can pass at base if the server handles the new Hello before the old connection's EOF. The unit test `an_orphan_expires_only_by_its_own_connection` is the guard that reliably fails without the change.

## Checks performed

All checks ran in a scratch clone at the head SHA, with the build output in `$TMPDIR`.

- **`cargo test -p rusty_mux_server`:** 50 unit tests passed, including the new `an_orphan_expires_only_by_its_own_connection`. Every integration test, all 4 new `takeover.rs` tests among them, plus one unit test, failed on `bind`/`socket` with EPERM. The sandbox forbids creating AF_UNIX sockets; Python's `socket(AF_UNIX)` fails the same way.
- **`cargo test -p rusty_mux_tui`:** 30 of 31 unit tests passed. The failure is `ssh::tests::real_ssh_reads_one_owned_forward_of_the_exact_paths` ("Bad local forwarding specification"), in a file this PR doesn't touch. All 22 lifecycle tests failed on EPERM.
- **`cargo test -p rusty_mux_ctl`:** 63 of 64 unit tests passed, with the one failure on EPERM. `agent.rs` passed 2 of 2. `ctl.rs` passed 4 and failed 30, all on EPERM.
- **`cargo clippy` (server, tui, ctl, `--all-targets -D warnings`):** clean.
- **`python3 .github/scripts/changes.py check`:** 541 fragments ok.
- **Probe:** the orphan-lease unit probe described in finding 1, executed in scratch and then reverted.

## Validation gaps

- I couldn't run any socket-based test here: the new takeover tests, `a_trickling_answer_is_given_up_in_time`, the moved `a_split_window…` marker, or ctl. I also couldn't run any new test at base; my statements about base behaviour are source-traced. Settle this by running `cargo test -p rusty_mux_server -p rusty_mux_tui -p rusty_mux_ctl` at both SHAs on a host that allows AF_UNIX, and with CI's results on this head.
- Windows and real-sshd behaviour were not run.

## Verdict: **changes required**
