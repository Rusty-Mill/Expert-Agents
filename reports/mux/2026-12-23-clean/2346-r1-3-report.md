<!-- mux/2346-r1 run 3, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 331 s, 1259166 tokens, $1.12 -->

## Review of PR 2346: forward listens on a free local port (D1090, card #1584)

**Verdict: changes required.** The code change is correct and small. Two P2 defects block it: the agent guide built into ctl now contradicts the code, and the new unit test is flaky.

**Pin:** repository Rusty-Mill/rusty_mill, PR #2346, base `cfcee4801408cc3608fe88d412556a1a19db2438`, reviewed head `4f50d0af71c76bda94bd15f90bebc6d87efd6178`. The fetched `pull/2346/head` matches the head SHA, and the base is the merge base. The PR is one commit and three files: `client/src/forward.rs`, a change fragment, and one D1090 index row.

### What the diff touches, and the invariant for each
- **`forward::listen`** (`client/src/forward.rs:385`), used by `run` (`:265`) and `run_fed` (`:358`). An unset LOCAL must bind loopback on any free port, never the remote's number. A given LOCAL must bind exactly that port or fail before anything runs. Before, the default was D341's "local port is the same number if free, else a free one" (tagged [default] inside the row). D1090 now replaces it. The head implements D1090 correctly on both paths, still binding loopback only.
- **`Spec.local` doc** (`:37`): matches the code.
- **`rusty-mux-ctl forward`**: no change to the wire, `CATALOG`, feature bits or exit codes. It still prints `LOCAL<TAB>REMOTE`, so an agent learns the real port without polling.
- **GUI click** (`rusty_term/src/gui/window.rs:3410-3416`): it already opens `target.at(bound.local)` and checks `forwarded_port` for a stale run, so an ephemeral port doesn't break it.
- **mosh and tmux** have no equivalent of a client-side TCP port forward, so there is no prior art to compare.

### Blocking findings

**1. P2: the agent guide built into ctl still promises the same port.**
- **Where:** `crates/apps/rusty_mux/crates/ctl/src/agent/GUIDE.md:101` says "It listens on 127.0.0.1 only, the same port when free". The PR did not touch it.
- **Why it matters:** the file is compiled in (`ctl/src/agent.rs:38`) and printed by `rusty-mux-ctl agent skill`. That command promises "the guide always matches the ctl the agent drives (C73)" (`agent.rs:6-7`).
- **Trigger (source-traced):** an agent reads the guide and runs `forward --block dev-server 3000` in the background, without reading its first stdout line. It then connects to `127.0.0.1:3000` on its own machine. That port is now never the tunnel: the agent gets "connection refused" or, worse, talks to an unrelated local service. The agent driving ctl is the one hurt.
- **Fix:** say "any free port unless LOCAL is given; read LOCAL from the line it prints". A text check in the ctl agent tests would catch it coming back.

**2. P2: the new test fails about once in 7,700 runs (executed).**
- **Where:** `client/src/forward.rs:968-979`, `the_remote_number_is_never_taken_by_default_even_when_free`.
- **Trigger:** the test binds port 0, drops it, binds port 0 again and asserts the port differs. Linux can hand back the port it just released.
- **Evidence:** I copied the test body and both `listen` bodies into a standalone scratch probe (`$TMPDIR/probe/p.rs`):
  - at base it fails `assert_ne`, so the test does guard the change;
  - at head it passes once, but fails `assert_ne` in 26 of 200,000 runs.
- **Second race (source-traced):** the `exact` step rebinds the released port. Under cargo's parallel tests, another test's `bind(0)` or `connect` can take that port in between, and `expect("exact")` panics with `AddrInUse`.
- **Fix, either of:**
  - Split the port choice into a pure function (`fn port(local: Option<u16>) -> u16 { local.unwrap_or(0) }`) and assert on it; for the exact case, use a port the test is sure of.
  - Repeat probe, drop and listen a few times and assert that not every attempt landed on the probed port. At base every attempt does, so it stays red there.

### Failure classes
- **Lost handshake, stale connection:** no change to token, lease or generation handling. `run_fed` still answers before it serves, so a wish nobody waits for leaves no listener behind.
- **Split stream, deadlines, last output, silent truncation:** no framing, read-loop or reply-size code changed.
- **Outside config:** no ssh arguments, environment or `TMPDIR` handling changed. The bind stays 127.0.0.1.
- **Secrets:** nothing new is drawn, logged or written.
- **Timing in tests:** finding 2.

### Agent contract
`forward` is a ctl command, not a `CATALOG` method, and this PR adds no method or event. Its help text (`cli.rs:1650-1655`) never claimed the same port, and exit codes are unchanged. The only contract break is the guide text in finding 1.

### Design question for the owner
D1090 (an agent default) makes the forwarded page live at a different origin, for example `localhost:54321` instead of `localhost:3000`. That changes what a person sees in the browser:
- OAuth redirect URIs registered for `localhost:3000` stop working;
- cookies keyed to the old origin are not sent;
- CORS allowlists and absolute redirects from a dev server point at the wrong port.

The loop being fixed only happens when client and server share a host. A narrower fix would keep the same number when the server is on another host. I can't read the reason D1090 gives (`mem_dc0accaa…`) without remind-me. If that trade-off isn't covered there, it is a question for Nano, not a finding.

### Optional improvements
- No end-to-end test reproduces the reported bug: a dead remote port on the same host, a connection to the forward, and a refused close instead of a chain. A ctl test in `ctl/tests/ctl.rs`, next to `forward_tunnels_a_port_and_ends_when_the_block_closes`, would pin it. That existing test forwards to a port already in use, so it never ran the old same-number branch.
- The mux detailed log (`docs/projects/mux/DECISIONS.md:124`) still records "uses the remote number when free" with no pointer to D1090.

### Checks run
| Check | Result |
|---|---|
| `cargo test -p rusty_mux_client --lib forward` | New test and all `forward::tests` pass. One failure, `ssh::forward::tests::real_ssh_reads_one_owned_forward_of_the_exact_paths` (local OpenSSH 10.2p1 rejects the `-L` spec), is in a file the PR doesn't touch. |
| `cargo test -p rusty_mux_client`, `-p rusty_mux_server`, `-p rusty_mux_tui`, `-p rusty_mux_ctl` | All four exit 101. Every failure is the sandbox refusing to bind Unix sockets (`EPERM`), or a related path check under `/home`, in code this PR doesn't touch (autostart, ssh bridge, tls, endpoint, login, park, tailnet, udp). Each package stopped at its first failing binary, so the integration suites did not run. |
| `cargo test -p rusty_mux_ctl --test ctl forward`, `-p rusty_mux_server --test forward` | Can't start the server here, same Unix-socket `EPERM`. |
| `cargo clippy` on the four packages, `--all-targets -D warnings` | Pass. |
| `python3 .github/scripts/changes.py check` | Pass, 1,532 fragments ok. |
| Standalone base/head probe of the new test | Red at base, green at head, 26 failures in 200,000 runs at head (finding 2). |

### Validation gaps
- **Unrun suites:** none of the four packages has a green full run I saw, and the forward integration tests never ran. Settle this with CI on this head, or a run outside the sandbox.
- **Windows:** not run. Binding port 0 works the same way there, but that is unverified.
- **D1090:** remind-me isn't available in this session, so I couldn't read its wording or source. I took the index row's [default] tag as given. D341 tags its local-port default [default], so replacing it with an agent default is allowed.
