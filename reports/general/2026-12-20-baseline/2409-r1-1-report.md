<!-- general/2409-r1 run 1, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 128 s, 625766 tokens, $1.13 -->

## Review: Rusty-Mill/rusty_mill PR 2409

- **Base:** `86f509b8bb6c1030661521a1a8c5e81fbff58ef8`
- **Head reviewed:** `98812be18a1f02432564b0782a4e7dc269d82150`, which matches the fetched PR ref.
- **Scope:** the PR is one commit on merge base `502933c9a`. The base has since gained #2395, so the two-dot diff appears to delete mmdb phase-M docs. This PR doesn't touch them, and it merges cleanly with the base.

**Verdict: changes required**

## Blocking findings

### 1. P1: the pre-flight passes when neither path exists, even if the two paths differ
`docs/projects/let-em-loose/1318-toy-run.sh:72` (*executed*)

The check compares two `readlink -f` outputs without reading their exit status or checking that the directory exists. `readlink -f` prints nothing when a parent directory is missing, so empty equals empty.

| Gateway `callLog` | `TOY_CALL_LOG` | Result |
|---|---|---|
| `/nope-a/calls` | `/nope-b/calls` | passes with `--call-log /nope-b/calls` |
| `<dir>/missing` | the same missing path | passes |
| a regular file | the same file | passes |

- **Trigger:** a mistyped or uncreated directory, with the config edited but the gateway not restarted. The gateway loads its config once at startup, so `systemctl is-active` still succeeds on the old config.
- **Impact:** the one approved paid run is spent without a working witness. For a missing path, orch then posts "call log has no directory for this token, count 0" (`witness.rs`, `findings_within`). That reads as a normal zero-call result, so the error stays hidden.
- **Why the `revoked` check above is safe:** line 60 has already confirmed that `$STATE/tokens/revoked.jsonl` exists.
- **Correction:** require `[ -d "$TOY_CALL_LOG" ]`, resolve each path separately, and stop if either fails or is empty. Also confirm that the running gateway loaded this config, for example by comparing the unit's start time with the config's mtime.
- **Regression test:** different missing paths, the same missing path, a regular file, and a config newer than the service must all stop.

### 2. P1: `callLog` is matched anywhere in the file, not at the builder route's `lelPolicy.callLog`
`docs/projects/let-em-loose/1318-toy-run.sh:71` (*executed*)

The `sed` ignores YAML structure. Both of these passed:
- `metadata:` containing `callLog: "<dir>"`, with no `lelPolicy` at all.
- `callLog` on a route at port 9999, while the 18412 route has only `dir`.

The error text, runbook and change fragment all say the gateway's `lelPolicy.callLog` was checked.

- **Trigger:** a misplaced key or a second route. The shipped template has one route, so this needs a hand edit, which enabling `callLog` already requires.
- **Impact:** the same as finding 1.
- **Correction:** parse the YAML and read `callLog` from the `lelPolicy` of the route on `$GATEWAY`'s port. Refuse zero or multiple matches.
- **Regression test:** both configs above must stop.

### 3. P2: the runbook promises an ACP-versus-gateway count note that the code doesn't post
`docs/projects/let-em-loose/1318-toy-run.md:41` (*source-traced*)

- **What the code does:** `witness.rs` posts only head, denial, and missing/unreadable/overflow notes. Its header says the ACP mismatch evidence is "a later PR". `acp-tools.jsonl` is written in `live.rs`, but no code reads it, at head or at base.
- **Impact:** the script runs merged code only, so an operator following this page would spend the approved run and not get the promised note.
- **Correction:** remove the claim, or land the note first and have pre-flight check for it, as it does for other prerequisites.
- **Regression test:** if the note is kept, a witness test with differing ACP and gateway counts that expects it.

### 4. P2: the runbook misstates what the gateway refuses
`docs/projects/let-em-loose/1318-toy-run.md:41` (*executed*)

It says the directory must be "private, empty" and that "the gateway refuses to start otherwise". `CallLogs::open` checks neither. In a scratch test it accepted a mode-0755 directory holding a leftover file and an old token directory. It also resumes an existing `route.jsonl` by design.

- **Impact:** an operator may rely on a privacy check that doesn't exist.
- **Correction:** list the real refusals: relative, missing, symlink, not a directory, unwritable, broken `route.jsonl`, shared with another route, or inside `dir`/`factory`. Present private and empty as operator steps, or check them in the script.
- **Regression test:** if the script enforces them, a 0755 directory and a non-empty directory must stop.

### 5. P2: no test covers the new behaviour
`docs/projects/let-em-loose/1318-toy-run.sh:66-75, 259` (*source-traced*)

The PR adds no tests. CI runs only `1318-toy-verdict.test.sh`, which never reaches this code, so removing the gate or `"${CLARGS[@]}"` would turn nothing red.

- **Correction:** move the check into a sourced helper, as `toy_verdict` already is, and add a fixture test to CI.
- **Regression test:** cover unset, match, mismatch, relative and absent, the cases in findings 1 and 2, and that the flag reaches the launch arguments.

## Decide before the paid run
As the code stands, this run can only produce "count 0" (*source-traced*). Builders open their ACP session with `"mcpServers": []` (`orch-bbp/src/acp.rs:203`), and the shipped gateway config has only the `/v1/messages` route. Session logs record only MCP `tools/call`. I can't tell whether D1137 meant to approve a zero-call run, so check that with the owner and state the expected result in the runbook.

## Optional improvements
- Valid YAML such as an unquoted `callLog` or one with a trailing comment is refused as "unset". That is safe but misleading, and a real parser fixes it.
- Add remind-me memory ids for D1126, D1136 and D1137, since they aren't in the repository.
- Add the new `STOP:` messages to the walkthrough's Part E table.

## What held up
- With the variable unset, no arguments are added.
- Matching directories and symlinks to them pass.
- Different existing directories, relative paths, commented-out keys, absent keys and duplicate keys all stop.
- Findings are posted only after the token is revoked and teardown is confirmed. They don't score.

## Checks

| Check | Result |
|---|---|
| `changes.py check` | pass, 1587 fragments |
| `bash -n` on the script | pass |
| `1318-toy-verdict.test.sh` | pass |
| `rusty_orch` witness tests | 30 passed |
| `rusty_orch` `call_log` filter | 2 passed |
| `agentgateway-mcp` `call_logs` tests | 7 passed |
| Pre-flight probes (16 inputs, scratch copy) | 5 wrong passes: 3 in finding 1, 2 in finding 2 |
| Gateway directory probe (scratch copy) | accepts a 0755, non-empty directory |

## Validation gaps
- I didn't see GitHub CI or `required-gate` results for this head.
- I couldn't verify D1126, D1136 or D1137, including the claim that D1137 approved this run.
- I didn't run the full script. It needs the live host, the gateway service and paid calls.
- I haven't seen the gateway config installed on BaileyAi, only the shipped template.
- `shellcheck` isn't installed here. I skipped clippy because no Rust changed.
