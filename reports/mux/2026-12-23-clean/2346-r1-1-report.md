<!-- mux/2346-r1 run 1, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 344 s, 1299061 tokens, $1.07 -->

**Review of Rusty-Mill/rusty_mill PR #2346: changes required.** The code fix is correct and its test guards it. But the guide that `rusty-mux-ctl agent skill` prints to agents still promises the old port behaviour, and one decision row is now stale.

- **Repository:** Rusty-Mill/rusty_mill
- **PR:** #2346, "fix(mux): forward listens on a free local port, never the remote's number (D1090, #1584)"
- **Base:** `cfcee4801408cc3608fe88d412556a1a19db2438`
- **Head:** `4f50d0af71c76bda94bd15f90bebc6d87efd6178`. The fetched `pull/2346/head` matches it, and the base is its merge-base.
- **Diff:** `client/src/forward.rs` (+18/−15), a change fragment, and one index row (D1090) in `docs/projects/rusty_term/handoff/DECISIONS.md`.

## Step 1: what the diff touches
- **Only `forward::listen`** (forward.rs:382-387) and the `Spec::local` doc comment (forward.rs:37-38). No wire message, catalog method, feature bit, lease or token logic, or stream filter changes.
- **Invariant:** the client binds loopback only. With no LOCAL it takes any free port (D1090, replacing D341's "same number if free" default). With LOCAL it binds exactly that port or fails before anything runs. The real port always reaches the caller.
- **Both callers report the real port:** the first bind (forward.rs:265-271) and later requests (forward.rs:358-368) both pass on `local_addr()`. ctl prints `LOCAL<TAB>REMOTE` (ctl/src/lib.rs:1373-1378), and the GUI opens the link at `bound.local` (rusty_term window.rs:3410-3418).
- **Prior art:** mosh and tmux have no port forwarding. OpenSSH `-L` needs an explicit local port, so it doesn't settle the default.

## Step 2: failure classes
- **Ruled out, nothing in the diff they could reach:** lost handshake, stale connection, split stream, deadlines, last output, silent truncation and secrets. No message, generation, buffer, filter, read loop or file is touched.
- **Outside config:** ruled out; no ssh or environment input is involved.
- **Timing in tests:** the new test drops a probe listener, then expects `listen(None, free)` not to return `free`. At head the kernel could hand out `free` again for port 0 (about 1 in 28k), so it can flake. This goes under optional improvements, not blocking.
- **The bug itself (source-traced):** at base, with client and server on one host and nothing on remote port R, the client bound 127.0.0.1:R. A connection there made the server dial 127.0.0.1:R, which reached the client's own listener again. That chained until the 16-connection cap. At head the default bind is ephemeral, so the server's dial is refused and the local connection closes (`a_refused_forward_closes_the_local_connection`).

## Blocking findings

### 1. P1: the agent guide still promises "the same port when free"
- **Where:** `crates/apps/rusty_mux/crates/ctl/src/agent/GUIDE.md:101`, which says "It listens on 127.0.0.1 only, the same port when free…".
- **How agents get it:** the file is compiled into ctl (`ctl/src/agent.rs:38`) and printed by `rusty-mux-ctl agent skill` (`agent.rs:105`).
- **Trigger:** any agent that follows the guide.
- **Failure (source-traced):** an agent runs `rusty-mux-ctl forward --block dev-server 3000 &` and, as the guide says, uses `http://127.0.0.1:3000`. At head the listener is on an ephemeral port, so the agent gets ECONNREFUSED. Worse, it may reach some other service on port 3000 of its own machine and take that for the remote dev server. At base the sentence was true whenever 3000 was free; this PR makes it always false. The ctl help (`cli.rs:1650-1655`) and the CAPABILITIES C81 row are already accurate.
- **Required correction:** say it listens on a free 127.0.0.1 port unless LOCAL is given, and that the agent must read the printed `LOCAL<TAB>REMOTE` line to learn it.
- **Regression test:** a ctl unit test asserting that GUIDE describes the printed LOCAL as the port to use and does not contain "same port when free".

### 2. P2: the mux decision for C81 slice 2 still records the old default
- **Where:** `docs/projects/mux/DECISIONS.md:124` (2026-11-19, C81 slice 2) still says ctl "uses the remote number when free and else a free port". The new D1090 row points back at D341, but nothing marks this row as replaced.
- **Who is hurt:** a later agent or reviewer reading the mux pack takes the old behaviour as current design.
- **Required correction:** add a pointer to D1090 on that row. Under CLAUDE.md that edit belongs to `rusty-term-expert`. No test applies.

## Design questions (for the owner, not findings)
- **D1090 reverses a default inside D341, which is tagged [stated].** The same-number rule was itself marked [default], so an agent default may replace it. CLAUDE.md, though, says defaults never reverse a [stated] row. I couldn't check the remind-me entry `mem_dc0accaa…` or who wrote it, so it's worth Nano confirming.
- **The new default costs people with absolute-port apps.** Same-number forwarding kept working those dev setups whose URLs carry the port: Vite or HMR websockets to `localhost:5173`, OAuth redirect URIs registered for `localhost:3000`, CORS origins. With an ephemeral port they break unless the user gives `3000:3000`. An alternative is to avoid the same number only when client and server share a host.

## Optional improvements
- `listen` now ignores its `_remote` parameter (forward.rs:385); it could be removed from the signature and both callers.
- Make the new test flake-free, for example by retrying when the kernel returns `free` again.
- Add an end-to-end ctl test of the real scenario: client and server on one host, forward a dead port, connect, and expect a quick close rather than a chain.
- An explicit `forward R:R` on the same host with nothing listening on R still loops, up to the cap. Consider a warning in the help text.

## Step 3: agent contract
- **Catalog, MCP, feature bits, exit codes:** no catalog method, event or feature bit changes. ctl exit codes are unchanged (`Stopped | BlockClosed` gives 0).
- **Agents can learn the port without polling:** ctl prints the bound port on stdout.
- **Broken text:** only the GUIDE.md sentence (finding 1).

## Step 4: docs and scope
- **Accurate:** the change fragment, the ctl help and CAPABILITIES C81.
- **Stale:** GUIDE.md and mux DECISIONS:124 (findings 1 and 2). The older fragment `changes/2026-11-19-mux-forward-ctl.md` is history and refers to the remote port, so it's fine.
- **Scope:** the change stays within C81 (card #1584). No scope drift.

## Step 5: tests
`the_remote_number_is_never_taken_by_default_even_when_free` (forward.rs:968) guards the change.
- **At head:** passes.
- **At base:** I put the same assertion into a scratch copy of the base tree. It fails (`left: 38841, right: 38841`), so the test does guard the change.

## Checks performed
| Check | Result |
|---|---|
| `python3 .github/scripts/changes.py check` | passed (1532 fragments ok) |
| `cargo clippy -p rusty_mux_client -p rusty_mux_ctl --all-targets -- -D warnings` | clean |
| `cargo test -p rusty_mux_client --lib forward` | 31 passed, 1 failed: `ssh::forward::tests::real_ssh_reads_one_owned_forward_of_the_exact_paths` (`Bad local forwarding specification` from OpenSSH 10.2p1). It fails the same way at base and the file is untouched, so it is not this PR. |
| New test, at head and at base | green at head, red at base |
| `cargo test -p rusty_mux_ctl` | lib: 257 passed, 1 failed (`EPERM` on a Unix-socket bind). The forward integration tests in `tests/ctl.rs` all fail at `UnixListener::bind` with EPERM. |
| `cargo test -p rusty_mux_server --no-fail-fast` | nearly all integration binaries fail at the same blocked socket bind; lib: 371 passed, 14 failed. The server is untouched by this diff. |
| `cargo test -p rusty_mux_tui --no-fail-fast` | lifecycle, scripted and udp: all failed at startup in the same sandbox |

## Validation gaps
- **Socket-based tests:** the sandbox refuses AF_UNIX binds, so I haven't seen the ctl, server or TUI integration suites pass at head. That includes `forward_tunnels_a_port_and_ends_when_the_block_closes` and `tests/forward.rs`. CI's results for this head are needed, or a run outside the sandbox.
- **No CI results seen** for this head.
- **Windows:** I couldn't run anything on Windows; the GUI click path on Windows is untested.
- **remind-me:** its tools weren't available, so I couldn't read D1090 (`mem_dc0accaa3e70489a90e7ad3237d039f9`) or confirm who wrote it.

## Verdict
**Changes required** (one P1, one P2).
