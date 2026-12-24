<!-- mux/2346-r1 run 5, variant baseline, prompt 1f18eabb773862c7d615a9edb7f1650f3bb08663, model claude-opus-5-5, 2.1.358 (Claude Code); 279 s, 1096282 tokens, $0.93 -->

I'm requesting changes: the fix itself is correct, but the PR leaves an agent-facing doc saying the opposite and adds a test that can fail at random.

**Review of Rusty-Mill/rusty_mill PR 2346**
- Base: `cfcee4801408cc3608fe88d412556a1a19db2438`
- Reviewed head: `4f50d0af71c76bda94bd15f90bebc6d87efd6178` (the fetched `pull/2346/head` matches it)
- One commit: "fix(mux): forward listens on a free local port, never the remote's number (D1090, #1584)".

## Invariants (step 1)
The diff touches no wire message, state machine, `CATALOG` entry or byte filter. It changes only `listen()` in `client/src/forward.rs`, which both forward paths call (`run` at :265, `run_fed` at :358). It also adds a change fragment and a D1090 index row.

- **Rule being changed:** D341's default was "local port is the same number if free, else a free one". D1090 [default] replaces it with "any free port unless LOCAL is given". The clause D341 replaces was itself tagged [default], so a new default may replace it.
- **Invariants:** the client binds loopback only (D341, unchanged at :386), and a given LOCAL stays exact.
- **Bug confirmed by reading the code:** with client and server on one host and nothing listening on R, the old code bound 127.0.0.1:R. The server's dial to 127.0.0.1:R then reached that listener, which opened another forward, and so on in a loop. The new code removes that for the default case.
- **Other callers are fine:** Wheelhouse passes `local: None` (`wheelhouse/src/source.rs:2621`), and the GUI rewrites the link using `bound.local` (`rusty_term/src/gui/window.rs:3413`). Nothing assumed local == remote.

## Blocking findings

**P2-1: the agent guide still promises the old port rule.** `crates/apps/rusty_mux/crates/ctl/src/agent/GUIDE.md:101` says "It listens on 127.0.0.1 only, the same port when free". It is built into ctl's agent docs (`ctl/src/agent.rs:38`).
- *Trace (source-traced):* an agent runs `rusty-mux-ctl forward --block dev-server 3000` against a remote host. Following the guide, it connects to `localhost:3000` on the client and reaches nothing, or an unrelated local service. The port the forward actually uses is only in the LOCAL column of the output.
- *Who is hurt:* an agent driving ctl.
- *Fix:* say it listens on a free port and prints it as LOCAL, and that `LOCAL:REMOTE` picks the port.
- *Test:* none needed beyond a doc check. Optionally assert that the GUIDE text never says "same port".

**P2-2: the new test can fail at random.** `client/src/forward.rs:968-979`, `the_remote_number_is_never_taken_by_default_even_when_free`.
- *How it fails:* the test frees port `free`, then asserts that binding port 0 returns a different port. That is kernel behaviour, not something the code guarantees.
- *Measured:* 5 in 100,000 bind/close/bind cycles on this kernel got the same port straight back (script `$TMPDIR/reuse.py`). That fails the `assert_ne!` about 1 time in 20,000.
- *Second race:* `listen(Some(free), 1).expect("exact")` panics if another test running at the same time grabs `free` first.
- *Precedent:* the repo already had this kind of flake in the merge queue (`changes/2026-10-26-embedder-cache-test-fixture.md`). The old test held its listener open, so it had neither race.
- *Fix:* move the port choice into a pure function (`fn port(local: Option<u16>, _remote: u16) -> u16`) and test that, or retry the bind until it differs. Keep the exact-LOCAL check on a port that is reserved deterministically.
- *Regression test:* a ctl test in `ctl/tests/ctl.rs` that forwards a port nothing listens on, connects to LOCAL, and expects EOF within `PATIENCE`. At base it should hang in the loop and fail.

## Failure classes (step 2)
| Class | Result |
|---|---|
| Lost handshake, stale connection | Ruled out: no lease, token or connection state is touched; the bind happens before any message. |
| Split stream, deadlines, last output, silent truncation | Ruled out: no byte path, read loop or reply changes. |
| Outside config | Ruled out: no ssh or environment input; the bind stays on 127.0.0.1. |
| Secrets | Ruled out: nothing is logged and no file is written. |
| Timing in tests | Finding P2-2. |

## Agent contract (step 3)
- No catalog method or event changes, and no feature bit is needed.
- `forward` already prints `LOCAL<TAB>REMOTE` (or JSON with `--json`), so an agent can read the port without polling.
- Exit codes are unchanged.
- Only the GUIDE text is wrong (P2-1).

## Design questions
None.

## Optional improvements
- An explicit `forward R:R` with client and server on one host still loops. That behaviour predates this PR and the user asked for that port, but the forward could refuse a LOCAL equal to REMOTE when the server is on the same host.
- `listen`'s `_remote` parameter is now unused and could be dropped.
- Neither the D341 row nor the 2026-11-19 C81 slice-2 row in `docs/projects/mux/DECISIONS.md:124` (which still says "uses the remote number when free") points to D1090. Adding a pointer is for the rusty-term expert's index rows.

## Checks run
| Check | Result |
|---|---|
| `python3 .github/scripts/changes.py check` | Passed ("1532 fragment(s) ok"). |
| `cargo clippy -p rusty_mux_client -p rusty_mux_ctl --all-targets -- -D warnings` | Passed. |
| `cargo test -p rusty_mux_client --lib forward` at head | 31 passed, 1 failed. The failure, `ssh::forward::tests::real_ssh_reads_one_owned_forward_of_the_exact_paths`, also fails at base, so it was already broken and this PR doesn't touch it. |
| New test at base (scratch copy under `$TMPDIR`) | Fails, so it does guard the change. |
| `cargo test -p rusty_mux_ctl` | 257 of 258 unit tests passed. The one failure, `the_library_refuses_bridge_without_connecting`, and nearly all integration tests fail because the sandbox blocks binding Unix sockets (`PermissionDenied`). That includes `forward_tunnels_a_port_and_ends_when_the_block_closes`. |
| `cargo test -p rusty_mux_server`, `-p rusty_mux_tui` | Failed broadly for the same reasons: Unix sockets are blocked, and the scratch temp dir sits under `/home`, which the runtime-dir check refuses. These results say nothing about this diff, and neither crate calls the changed function. |

## Validation gaps
- **ctl integration tests:** these need Unix sockets, which this sandbox denies, so I could not see them pass. CI or an unsandboxed run of `cargo test -p rusty_mux_ctl --test ctl forward` would settle it.
- **Server and TUI suites:** they failed only for environment reasons, but I did not see them pass, so CI's result is needed.
- **Windows:** not run.
- **D1090:** remind-me isn't available in this session, so I could not check the wording behind `mem_dc0accaa3e70489a90e7ad3237d039f9` or who authored it.

## Verdict
**Changes required** (P2-1, P2-2).
