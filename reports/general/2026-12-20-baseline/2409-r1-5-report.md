<!-- general/2409-r1 run 5, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 170 s, 784825 tokens, $1.25 -->

# Review: Rusty-Mill/rusty_mill PR 2409

- **Base:** `86f509b8bb6c1030661521a1a8c5e81fbff58ef8`
- **Reviewed head:** `98812be18a1f02432564b0782a4e7dc269d82150`. The fetched `pull/2409/head` matches it.
- **Verdict: changes required**

**Diff scope:** the PR is one commit touching three files: the change fragment, `1318-toy-run.md` and `1318-toy-run.sh`. The two-dot diff also appears to revert `phase-m.md` and delete its fragment. That is only because the base moved past the merge-base (`502933c9a`). A trial merge keeps both files, so it is not a finding.

## Blocking findings

### 1. P1: the call-log pre-flight passes when the gateway is not logging there
`docs/projects/let-em-loose/1318-toy-run.sh:71-74`

I ran lines 68-75 verbatim against fixture configs. These three cases should be refused, but all passed (*executed*):

| Gateway config | `TOY_CALL_LOG` | Result |
|---|---|---|
| `callLog: "/absent-a/calls"` | `/absent-b/logs` (a different path) | passes with `--call-log /absent-b/logs` |
| `callLog` names a directory that doesn't exist | the same path | passes |
| `callLog` nested under `jwtAuth`, not `lelPolicy` | the same path | passes |

- **Empty equals empty:** `readlink -f` prints nothing when a parent directory is missing. Its exit status is lost inside `[ ... ]`, so two different paths compare equal.
- **Key matched at any depth:** the `sed` accepts `callLog:` anywhere, although the error text and docs say `lelPolicy.callLog`. The gateway's config parser accepts the misplaced key and leaves `call_log` as `None` (*executed* probe), so nothing is logged.

**Impact:** orch reads a missing directory as "call log has no directory for this token, count 0" (*executed* on `witness::findings`). The one approved paid run would then post a false "no calls" finding on the claim instead of stopping.

**Correction:**
- Resolve each path separately and refuse a failed or empty result.
- Require an existing directory.
- Read `callLog` only from the `lelPolicy` of the route the builders use.

**Regression test:** the three rows above must each STOP.

### 2. P2: the script can delete the live call-log directory it just approved
`docs/projects/let-em-loose/1318-toy-run.sh:69-75`, with the existing `rm -rf "$T"` at line 103

**Scenario:** an earlier attempt stopped after step 2, so `~/toy-1412` carries the script's mark. The operator then sets `callLog` and `TOY_CALL_LOG` to `~/toy-1412/calls`. Pre-flight passes, and step 2 deletes the directory while the gateway is using it.

I ran the real lines 81-82 and 103-105 in a fake home, and the log directory was deleted (*executed*). Orch would then find no token directory and report count 0 (*source-traced*).

**Correction:** refuse a resolved `TOY_CALL_LOG` that equals `$T`, is inside it, or contains it.

**Regression test:** a call log under a marked `$T` must STOP and survive.

### 3. P2: the runbook promises a count note that the code cannot post
`docs/projects/let-em-loose/1318-toy-run.md:41`

It says orch posts findings "including the ACP-versus-gateway count note (D1126)". No code at the head or the base does this (*source-traced*):
- `witness.rs` posts only session heads, denials, and missing, unreadable or overflow notes. Its header says the ACP mismatch evidence is "a later PR".
- `live.rs` only writes `acp-tools.jsonl`, and the 2026-12-11 fragment calls that "capture only".

**Impact:** the owner could spend the single approved run expecting evidence it cannot produce.

**Correction:** remove the claim, or land the comparison first and make this PR depend on it. If the comparison lands, its test should assert that the count finding is posted.

### 4. P2: the runbook misstates what the gateway refuses at startup
`docs/projects/let-em-loose/1318-toy-run.md:41`

It says the directory must be "private, empty" and "the gateway refuses to start otherwise". A gateway given a mode-0777 directory containing a junk file started normally (*executed*). `CallLogs::open` checks neither permissions nor emptiness, and it deliberately resumes an existing `route.jsonl`.

**Impact:** an operator relying on this would not notice a world-writable witness directory.

**Correction:** list the real startup checks: absolute, existing, not a symlink, writable, not shared with another route, not inside `dir` or `factory`, and a valid `route.jsonl` chain. If private and empty are required, check them in the script and test that a 0777 or non-empty directory STOPs.

### 5. P2: the new pre-flight and argument passing have no test
`docs/projects/let-em-loose/1318-toy-run.sh:66-75, 259`

The PR adds no tests. CI's only toy-run test, `1318-toy-verdict.test.sh`, sources just the verdict helper, so it stays green if this whole change is removed (*source-traced*).

**Correction:** move the check into a sourceable helper, as was done for `toy_verdict`, and add a fixture test to CI. Cover unset, match, mismatch, relative path and the cases in findings 1 and 2. Also assert that `--call-log` reaches the `builder run` arguments.

## Optional improvements
- An unquoted `callLog` value, or one followed by a comment, is valid YAML but is reported as `'unset'`. It fails closed, but the message misleads. State the required quoting or parse the YAML properly.
- The shipped `deploy/claude-gateway.yaml` has only the `/v1/messages` model route, while per-session logs come from MCP `tools/call`. With that config, even a correct setup should report count 0. The runbook should say so.

## Promises that held
- Unset leaves the builder arguments unchanged.
- Matching directories add `--call-log <dir>`.
- A relative path, a simple mismatch, a missing config file and two `callLog` entries all STOP.
- The flag name and its absolute-path rule match `rusty_orch`.
- "No scoring evidence" and "no witness credential" match the code, which posts host findings only.

## Checks

| Check | Result |
|---|---|
| `changes.py check` | pass, 1587 fragments |
| `bash -n 1318-toy-run.sh` | pass |
| `1318-toy-verdict.test.sh` | every case I saw was ok; I viewed only the last lines and did not capture the exit code |
| `cargo test -p agentgateway --test mcp_call_log` | pass, 9 (7 existing, 2 probes), after building the example fixture it needs |
| `cargo test -p rusty_orch witness` | pass, 31 (30 existing, 1 probe) |

I did not run clippy or full crate suites, because no Rust changed. There were no new tests to run at the base. Probes ran in a scratch copy outside the reviewed tree.

## Validation gaps
- **CI and PR description:** access to `api.github.com` was denied, so I saw neither the PR body nor `required-gate`.
- **Decisions D1126, D1136 and D1137:** their text is not in the repository, so I could not confirm the claimed approval for this one run.
- **End-to-end run:** the script needs the real host, a live gateway and paid calls, so I tested only extracted fragments.
- **Running gateway:** the script reads the config file, not the live process. An edit made without a restart would go unnoticed. The existing `revoked` check has the same limit.
- **`shellcheck`:** not installed here.
