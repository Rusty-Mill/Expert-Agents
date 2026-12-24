<!-- mux/2346-r1 run 4, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 234 s, 792635 tokens, $0.84 -->

I couldn't approve PR 2346 (Rusty-Mill/rusty_mill): the fix is real, but the "never the remote's number" guarantee it claims doesn't fully hold. I found one P1 and two P2 problems. The verdict is **changes required**.

- **Base:** `cfcee4801408cc3608fe88d412556a1a19db2438`
- **Reviewed head:** `4f50d0af71c76bda94bd15f90bebc6d87efd6178`. `git fetch origin pull/2346/head` returned this same SHA, so the review is pinned.
- **Diff:** one commit, 3 files. It changes `client/src/forward.rs` (`listen` and its test), adds a change fragment, and adds an index row D1090 to `docs/projects/rusty_term/handoff/DECISIONS.md`.

## What the change touches, and the rule it must keep
- **`rusty_mux_client::forward::listen` / `Spec.local`.** There is no wire message, feature bit or catalog method in this diff. D341 makes "same number if free, else a free one" a `[default]`, so a new default (D1090) may replace it. The rule now claimed: with LOCAL left out, a forward must never listen on the remote's number, so a server on the same host never dials back into it.
- **Callers.** ctl `forward` reads `Bound.local` and prints `LOCAL<TAB>REMOTE` (`ctl/src/lib.rs:1380`). The Wheelhouse GUI click (`wheelhouse/src/source.rs:2622`, `2648`) rewrites the link from `Bound.local`. Neither assumed local == remote, so neither breaks.

## Blocking findings

**1. P1: a default forward can still bind the remote's number, so the self-dial loop this PR fixes remains.**
- **Where:** `crates/apps/rusty_mux/crates/client/src/forward.rs:382-387`. The same claim is made in the doc comment at `:37-38` and in the change fragment (`changes/2026-12-13-mux-forward-ephemeral-local-port.md:4,10`).
- **Trigger:** the remote port is in the OS ephemeral range (Linux 32768–60999 here, Windows 49152–65535) and free on a server on the same host.
- **Cause:** `bind(0)` can hand back that very number, because nothing stops it.
- **Trace (executed):** client and server on one host, nothing on remote port R. The person clicks the link, or an agent runs `forward R`. `listen(None, R)` binds port 0 and the kernel returns R. The app connects to R, the client opens a forward, the server dials 127.0.0.1:R and reaches the client's own listener again. Connections chain and the port stays held, which is the bug the fragment says is fixed.
- **Evidence:** a standalone probe with the head's `listen` (`$TMPDIR/probe/p.rs`) got the remote's own number back **30 times in 200,000** when it was free.
- **Who is hurt:** the person at the terminal, or an agent driving `forward`.
- **Fix:** when `local` is `None` and the bound port equals `remote`, bind again while still holding the first listener (that forces a different number), then drop the first.
- **Regression test:** take the bind call out behind a small function parameter. A fake that returns R first must cause the second bind and a result ≠ R. That test is red at the head and deterministic.

**2. P2: the new unit test is flaky in the same way.**
- **Where:** `forward.rs:968-979`, `the_remote_number_is_never_taken_by_default_even_when_free`.
- **Trace (executed):** the test frees `free`, then asserts `listen(None, free)` ≠ `free`. The probe shows the kernel returns `free` about 1.5 times in 10,000 runs, so the test fails at random. This repo has already fixed this kind of flake once (`changes/2026-10-26-embedder-cache-test-fixture.md`).
- **Fix:** the deterministic test from finding 1 replaces this assertion. Keep the "a given LOCAL stays exact" half.
- **Red without the change:** yes. The probe ran this test's body against the base `listen` and it failed, so it does guard the main change.

**3. P2: the agent guide still promises the old default.**
- **Where:** `crates/apps/rusty_mux/crates/ctl/src/agent/GUIDE.md:101` says "It listens on 127.0.0.1 only, the same port when free".
- **Why it matters:** this file is built into ctl with `include_str!` (`ctl/src/agent.rs:38`) and printed to agents by `agent skill` (C73). An agent that trusts it and connects to `localhost:REMOTE` on a remote host instead of reading the printed LOCAL gets "connection refused", or reaches whatever else is on that port.
- **Fix:** replace "the same port when free" with "on a free port unless you give LOCAL; use the LOCAL it prints".
- **Test:** none needed. It's a docs fix.

**4. P2: nothing tests the scenario the PR fixes from end to end.**
- **Gap:** the only end-to-end test, `ctl/tests/ctl.rs:3473` (`forward_tunnels_a_port_and_ends_when_the_block_closes`), forwards to a *live* service. The remote port is taken there, so the base also picks another port and the test passes either way.
- **Test needed:** a ctl test in `ctl/tests/ctl.rs`. Forward to a port that was freed and has nothing listening, assert LOCAL ≠ REMOTE, connect to LOCAL, and expect the connection to close (refused) within `PATIENCE` rather than chain. It would be red at the base.

## Failure classes
| Class | Result |
|---|---|
| Lost handshake, stale connection | Ruled out: no message, lease or token code changed. The GUI's per-connection run check (`ConnWriter`, `conn_gen`) is untouched. |
| Split stream, deadlines, last output, silent truncation | Ruled out: no stream, filter, timeout or reply path changed. |
| Outside config | Ruled out: the listener is still 127.0.0.1 only, and no ssh, environment or TMPDIR input is involved. |
| Secrets | Ruled out: no new file, log or drawn text. |
| Timing in tests | Finding 2. |
| Self-dial loop (this PR's own class) | Finding 1. |

## Agent contract
No catalog method, event, feature bit or exit code changed. The `forward` output (`LOCAL<TAB>REMOTE`, or `--json`) is unchanged. An agent must now read LOCAL instead of assuming it, which makes finding 3 matter.

## Design question (for the owner, not blocking)
D1090 drops same-number forwards for everyone, to fix a problem that only happens on one host. Remote dev setups often rely on the port number staying the same: an OAuth redirect URI, a CORS origin, or a frontend that calls `localhost:3000/api`. The GUI only rewrites the clicked link, so these break. An alternative is to keep the same number by default and refuse only when the server's dial lands on one of this client's own forward listeners. D1090 is a `[default]`, so this goes to `rusty-term-expert` / Nano.

## Optional improvements
- The D341 row in the rusty_term pack and the C81 slice-2 row in `docs/projects/mux/DECISIONS.md:124` still describe the old default and don't point to D1090. A pointer to D1090 would help, written by the pack's expert as AGENTS.md requires.
- The D1090 row sits between D341 and D361 rather than in number order.

## Checks
| Check | Result |
|---|---|
| `python3 .github/scripts/changes.py check` | Passed: 1532 fragments ok. |
| `cargo test -p rusty_mux_client --lib forward` | 31 passed, including the new test. 1 failed: `ssh::forward::tests::real_ssh_reads_one_owned_forward_of_the_exact_paths`. This PR doesn't touch that code; the local OpenSSH 10.2p1 rejects the `-L` spec. |
| `cargo test -p rusty_mux_ctl` | Unit tests: 257 passed, 1 failed. Integration tests: most failed. Every failure I inspected is EPERM on creating or binding a Unix socket, which this sandbox blocks. They show nothing about the PR. |
| `cargo test -p rusty_mux_server -p rusty_mux_tui --no-run` | Builds; not run, because they need Unix sockets. |
| `cargo clippy -p rusty_mux_client -p rusty_mux_ctl --all-targets -- -D warnings` | Clean. |
| Standalone probe | New test fails at the base `listen` and passes at the head; the head binds the remote's number 30 times in 200,000. |

## Validation gaps
- **Server, TUI and ctl integration suites:** not run, because the sandbox refuses `AF_UNIX` sockets. They need an unsandboxed run or CI for this head.
- **`real_ssh_reads_one_owned_forward_of_the_exact_paths`:** fails against the local OpenSSH 10.2p1. I didn't run it at the base to prove it was already failing; that needs a base build.
- **Windows:** the ephemeral range and binding behaviour there are untested; finding 1 should apply in 49152–65535.
- **Wheelhouse:** not built. Its API use is unchanged.
- **D1090:** I couldn't check that it exists in remind-me with this wording, because no remind-me tools are available in this session.

Verdict: **changes required**
