<!-- general/2409-r1 run 4, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 118 s, 751704 tokens, $1.21 -->

# Review: Rusty-Mill/rusty_mill PR #2409

- **Base:** `86f509b8bb6c1030661521a1a8c5e81fbff58ef8`
- **Reviewed head:** `98812be18a1f02432564b0782a4e7dc269d82150`. The fetched `pull/2409/head` matches it.
- **Verdict: changes required**

**Scope:** the base is ahead of the merge-base `502933c9a`. The two-dot diff therefore appears to delete `changes/2026-12-14-mmdb-phase-m-decision.md` and revert `phase-m.md`. The PR's one commit touches neither file, and a trial merge is clean, so this is not a finding. The PR really changes three files: the toy-run script, its runbook and the change fragment.

## Blocking findings

### 1. P1: the pre-flight passes when the gateway is not logging to `TOY_CALL_LOG`
`docs/projects/let-em-loose/1318-toy-run.sh:71-74`

The script, runbook and change fragment all promise a stop unless the gateway's `lelPolicy.callLog` is that same directory. I ran the block verbatim against test configs, and these wrong cases all printed PASS and set `--call-log`:

| Case | Config | `TOY_CALL_LOG` | Why it passes |
|---|---|---|---|
| a. Different, unresolvable paths | `callLog: "/srv/nope-b/calls"` | `/srv/nope-a/log` | `readlink -f` prints nothing for both, so empty equals empty. Only `LOGGED` is checked for being non-empty, and only before resolving. |
| b. Key in the wrong mapping | `callLog` directly under `policies:`, beside `lelPolicy` | same path | `sed` matches the key at any depth. |
| c. Another route | `callLog` on a different port's route, none on 18412 | same path | `sed` ignores which route it is reading. |
| d. Not a usable directory | same path in both | a missing directory, or a regular file | There is no `-d` check. |
| e. Symlink in the config | `callLog` is a symlink to the directory | the real directory | `readlink -f` resolves it, but the gateway refuses a symlinked `callLog`. |

- **Case b, executed against the real parser:** `agentgateway-config` parses it with `call_log = None`, and lint says nothing about the stray key.
- **Stale process, source-traced:** the only liveness check is `systemctl is-active`. If the operator edits `claude.yaml` and forgets to restart, the check passes against a gateway that is not logging. Cases d and e can only pass alongside an active gateway this way, because startup would refuse those paths.

**Impact:** the runbook calls this the one approved `--call-log` run, and it is paid. In these cases the witness usually posts "call log has no directory for this token, count 0". That is the same text it posts when a builder made no calls, so the run is spent and its evidence is misleading.

**Correction:**
- Require `TOY_CALL_LOG` to be an existing, non-symlink directory, and require both resolved paths to be non-empty.
- Read `callLog` from the `lelPolicy` of the route the builders use, not from any depth.
- Establish that the running gateway opened the directory. For example, require `route.jsonl`, which the gateway creates at startup, and a service start time later than the config's modification time.

**Regression test:** fixtures for cases a to e and a stale gateway, each expecting `STOP`.

### 2. P2: the runbook promises an "ACP-versus-gateway count note" that the code does not post
`docs/projects/let-em-loose/1318-toy-run.md:41`

**Failure scenario (source-traced):** an operator sets `TOY_CALL_LOG` and expects a count comparison on the claim, but none appears.
- `builder/witness.rs` posts only per-session head notes, denials, and none, unreadable or overflow notes. Its header says "the ACP mismatch evidence is a later PR (Q92)".
- `live.rs` writes `acp-tools.jsonl`, but nothing reads it back. Its change fragment calls it "capture only".
- Neither the head nor the base contains a comparison.

**Correction:** remove the claim, or land the comparison first and make this PR depend on it. If the comparison lands, add a `witness` test that asserts the count note.

### 3. P2: the runbook wrongly says the gateway refuses a non-private or non-empty directory
`docs/projects/let-em-loose/1318-toy-run.md:41`

The text reads "a private, empty directory; the gateway refuses to start otherwise".

**Failure scenario (executed):** `CallLogs::open` returned `Ok` for a mode-0777 directory holding a stray file and an old token directory. An operator relying on this sentence could leave the log directory open to other local users, believing the gateway had checked it. A directory also stops being empty once the gateway creates `route.jsonl`, and resuming that file is supported.

**Correction:** state what is enforced. The path must be absolute, an existing non-symlink directory, writable, not shared with another route, and not inside `dir` or `factory`, and any `route.jsonl` must verify. Present "private and empty" as operator advice, or have the script check it. If the script checks it, add a fixture with a 0777 directory.

### 4. P2: the new behaviour has no test
`docs/projects/let-em-loose/1318-toy-run.sh:66-75, 259`

**Failure scenario (source-traced):** CI runs only `1318-toy-verdict.test.sh`, which does not touch this block. Deleting the path comparison, or dropping `"${CLARGS[@]}"` from `launch`, would leave CI green.

**Correction:** move the check into a sourced function, as `toy_verdict` already is. Add an offline fixture test to `ci.yml` covering:
- unset, matching, mismatched, relative and missing-key inputs
- the finding 1 cases
- the flag reaching the builder command

## Optional improvements

- **Say that count 0 is the likely result.** Builders start with `"mcpServers": []` (`orch-bbp/src/acp.rs:203`), and the committed `claude-gateway.yaml` has only the `/v1/messages` route. `callLog` records only MCP `tools/call`. With that setup, even a correctly configured run should report count 0 for both builders. Confirm that is what the approved run is meant to show before paying for it.
- **Clearer error for unquoted paths.** A valid unquoted `callLog: /path` stops safely, but the message says `unset`. Say that the value must be double-quoted.
- **Walkthrough.** Add the new `STOP:` messages to the table in `1318-toy-run-walkthrough.md`.

## Promises that held

- Unset leaves the builder arguments unchanged (executed).
- Relative, commented-out, missing, mismatched and duplicate `callLog` values all stop (executed).
- The check runs before any paid step (source-traced).
- The witness posts only non-scoring `finding` notes and uses no witness credential (source-traced).

## Checks

| Check | Result |
|---|---|
| `python3 .github/scripts/changes.py check` | Pass, 1587 fragments |
| `bash -n 1318-toy-run.sh` | Pass |
| `1318-toy-verdict.test.sh` | The last cases shown were `ok`. I viewed only the tail and did not capture its exit status. |
| `agentgateway-config` and `agentgateway-mcp`, call-log tests plus my two probes | Pass, 2 and 25 |
| `rusty_orch` witness tests | Pass, 30 |
| Clippy | Not run, no Rust changed |
| New tests run at base | Not applicable, the PR adds none |

## Validation gaps

- D1126, D1136 and D1137 are cited only by this PR's own files. I could not verify what they say, including "the one `--call-log` run D1137 approved".
- I did not see the PR description or the CI and `required-gate` results, because the origin serves only the head ref.
- `shellcheck` is not installed here.
- I did not run the full script. It needs the BaileyAi host, a live gateway and paid builders. I also did not see the config installed on that host.
