<!-- mux/2346-r1 run 2, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 1526 s, 1485187 tokens, $1.22 -->

## Review of Rusty-Mill/rusty_mill PR #2346: changes required

The code change is correct and its new test guards it. The one blocking problem is that the guide `rusty-mux-ctl agent skill` prints to agents still describes the old default port.

- **Base:** `cfcee4801408cc3608fe88d412556a1a19db2438`
- **Head reviewed:** `4f50d0af71c76bda94bd15f90bebc6d87efd6178`. I fetched `pull/2346/head` and it matches this SHA.
- **Diff:** one commit, three files: `client/src/forward.rs`, a change fragment, and a new D1090 row in `docs/projects/rusty_term/handoff/DECISIONS.md`.

### What the diff touches, and the rule each must keep
| Item | Rule it must keep | Holds? |
|---|---|---|
| `listen()` (forward.rs:385) | Binds loopback only (rusty_term D341). A given LOCAL is used exactly and fails if taken (mux DECISIONS.md:124). Without LOCAL it now takes any free port, never the remote's number (D1090, which replaces D341's "same number if free"). | Yes |
| `Spec.local` doc (forward.rs:37) | Says the same as `listen` | Yes |
| ctl `forward` output (lib.rs:35-37) | `LOCAL<TAB>REMOTE` shows the port actually bound, so an agent reads it instead of guessing | Yes. `Bound` is still built from `local_addr()`. |
| GUI click (`wheelhouse/src/source.rs:2622`, `local: None`) | The link is rewritten to the port actually bound (D341, Q100) | Yes. It uses `bound.local`. |

**Prior art.** Neither mosh nor tmux forwards ports. The closest model is OpenSSH `-R 0:…`, which takes a free port and reports it. The new default matches that: take any free port and print it.

### Blocking findings

**P2: the agent guide still promises "the same port when free"**
- **Where:** `crates/apps/rusty_mux/crates/ctl/src/agent/GUIDE.md:101`. It is embedded at `ctl/src/agent.rs:38` and printed by `rusty-mux-ctl agent skill` (agent.rs:105).
- **What happens (traced in the source):** an agent reads "It listens on 127.0.0.1 only, the same port when free" and runs `rusty-mux-ctl forward --block dev-server 3000`. ctl now binds a free port such as 43601 and prints `43601\t3000`. An agent that trusts the guide and connects to `127.0.0.1:3000` on its own machine instead gets connection refused, or reaches some other local program on that port.
- **Who is hurt:** an agent driving ctl. The guide is the agent contract, and it is now wrong on every call that gives no LOCAL.
- **Fix:** say it listens on a free loopback port unless LOCAL is given, and that the agent must read LOCAL from the printed line.
- **Regression test:** a check in `ctl/src/agent/tests.rs` next to lines 656-658 (for example `assert!(!GUIDE.contains("same port when free"))`, or a check that the guide says to read LOCAL). It goes red at head as it stands.
- **Also stale:** the mux detailed log row for C81 slice 2 (`docs/projects/mux/DECISIONS.md:124`) still says "uses the remote number when free". Only `rusty-term-expert` writes that log, so it needs a superseding row that cites D1090. I don't mean this PR's author should edit the row.

### Failure classes
- **Lost handshake, stale connection, generations:** ruled out. No message, Features bit, lease or token code changed, and the `run_fed` generation checks in wheelhouse are unchanged.
- **Split stream, deadlines, last output, silent truncation:** ruled out. No byte path, timer or reply limit is touched.
- **Outside config:** ruled out. This forward travels inside the mux connection, not over `ssh -L`. The bind address is hardcoded to 127.0.0.1 and nothing reads the environment or ssh config.
- **Secrets:** ruled out. No new file, log line or prompt handling.
- **Timing in tests:** the new test has no sleep or `Notify`. Two small races remain: the kernel could hand back the same port by chance, or another process could take the freed port before the "exact" bind. Neither happened in 100 runs at head or 200 Python probe runs (see Optional improvements).
- **Agent contract:** `forward` is not a `CATALOG` method (no match in `schema.rs`). Exit codes and the Features bit are unchanged, and the printed line still lets an agent wait for the outcome without polling. The only break is the guide text above.

### Design question for the owner (not a finding)
D1090 makes the local port different from the remote one on every forward without LOCAL, including the common case where client and server are on different machines. That was the case D341's same-number default served. Dev setups that tie absolute `localhost:3000` URLs to the port (OAuth redirect URIs, CORS allowlists, HMR socket URLs) now break unless the user passes `3000:3000`. The GUI's link rewrite only fixes the first click.

The other choices:
- (a) Keep the same number unless client and server share a host.
- (b) Detect the self-dial instead (the client sees a forward accepted on its own listener).
- (c) Accept the change as D1090 states it.

D341's row is tagged `[stated]` as a whole, but this sub-default is written as `[default]`, so an agent revising it looks permitted. I could not check the D1090 memory (`mem_dc0accaa…`) because no remind-me tools were available in this session.

### Optional improvements
- `listen(local, _remote)` no longer uses `remote`. Dropping the parameter makes the rule plain to read.
- To remove the small chance of a false failure, the new test could retry `listen(None, free)` a few times and fail only if every try returns `free`.
- An end-to-end regression for the real bug, with client and server on one host and nothing listening on REMOTE: a connection to LOCAL should be refused once and no second forward should be accepted. It belongs in `ctl/tests/ctl.rs` beside `forward_tunnels_a_port_and_ends_when_the_block_closes`. That existing test cannot tell the old and new defaults apart, because the service holds the remote port, so the base also fell back to a free port.
- The D1090 row sits in the middle of a file whose header says "Append-only. Newest last.", and it says "replaces" where the header's convention is `supersedes D<n>`.

### Tests and checks
- **New test `the_remote_number_is_never_taken_by_default_even_when_free`:** passes 100 of 100 runs at head. With the base `listen()` and this test in a scratch copy, it fails at forward.rs:977 (`left: 43601, right: 43601`), so it guards the change.
- **A mistake of mine, now corrected:** my first full run reported this test failing at head. The cause was a target directory I had shared with the base scratch build. With separate target directories the result is the one above.
- **`cargo test --no-fail-fast` at head and at base** (separate target directories):

| Crate | Head | Base | Difference |
|---|---|---|---|
| `rusty_mux_client` | 94 passed, 8 failed | 93 passed, 9 failed | Only the new test |
| `rusty_mux_tui` | 217 passed, 50 failed | 217 passed, 50 failed | None |
| `rusty_mux_ctl` | 283 passed, 82 failed | 283 passed, 82 failed | None |
| `rusty_mux_server` | 345 passed, 375 failed | 389 passed, 331 failed | Extra lib failures at head |

- The failures in client, tui and ctl are the same set at both SHAs: tests that spawn a server, use unix sockets or need real `ssh`, tailscaled or TLS, which this sandbox blocks.
- The extra server failures at head are environmental. The server crate is byte-identical between base and head and does not depend on `rusty_mux_client`, and the spool tests I reran on their own pass.
- **Clippy:** `cargo clippy -p rusty_mux_client -p rusty_mux_ctl -p wheelhouse --all-targets -- -D warnings` is clean.
- **Change fragments:** `python3 .github/scripts/changes.py check` reports 1532 fragments ok. The new fragment's claim matches the code.

### Validation gaps
- These integration tests could not run here and fail the same way at base: ctl `forward_*`, `server/tests/forward.rs`, and the TUI lifecycle tests with the stand-in `ssh`. CI or an unsandboxed `cargo test -p rusty_mux_ctl --test ctl forward` would settle them.
- How `bind(0)` behaves on Windows was not run.
- I did not look at the PR's CI status.
- I could not save a remind-me checkpoint because the tools were unavailable.

**Verdict: changes required.** The fix is the stale `GUIDE.md:101` text, with a regression check in `ctl/src/agent/tests.rs`.
