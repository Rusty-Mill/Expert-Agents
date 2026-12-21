<!-- general/2409-r2 run 1, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 173 s, 417308 tokens, $0.97 -->

**Verdict: changes required.** K1 is fixed. K2 is only partly fixed: the new parser still accepts configs where the gateway logs somewhere else.

- **Repository / PR:** Rusty-Mill/rusty_mill #2409
- **Base:** `86f509b8bb6c1030661521a1a8c5e81fbff58ef8`
- **Reviewed head:** `86b9c264bd1d997b80a83f478453f7b74b367f71`, which matches the fetched PR ref

The base-to-head diff appears to revert the mmdb phase-M docs. It doesn't: the branch forked at `502933c9`, before #2395 landed. The PR's own change is six files, and a trial merge with the base is clean.

## Prior findings

| ID | Status | Evidence |
|---|---|---|
| K1 | **Fixed** | With `readlink` stubbed to fail, or to return nothing with status 0, the check refuses (executed). Putting the old comparison back turns two fixtures red. |
| K2 | **Partly fixed** | A `callLog` under a sibling mapping or nested deeper is now refused. Findings 1 and 2 are what remains. |

## Blocking findings

### 1. P1: a path in a trailing comment is taken as the `callLog` value
`docs/projects/let-em-loose/1318-call-log-check.sh:20`

The regex `/"[^"]+"[[:space:]]*$/` matches the last quoted string on the line, not the value after `callLog:`.

- **Trigger:** a config line with a quoted path in a trailing comment.
- **Scenario (executed):** I used the deploy template with this line and set `TOY_CALL_LOG=/…/cl`:
  ```yaml
  callLog: /…/other  # was "/…/cl"
  ```
  - `toy_call_log_ok` returns 0, but the gateway's own config parser reads `/…/other`.
  - The check also passes when the real value is single-quoted, double-quoted, or empty (`callLog: # "/…/cl"`).
- **Result:** the single approved paid run starts with orch reading the wrong directory. It would then post "no directory for this token, count 0" on the claim (source-traced, `witness.rs`).
- **Correction:** match the whole line, `callLog:` then one quoted value then end of line, and refuse anything else.
- **Regression tests:** the four variants above, each expecting refusal.

### 2. P1: the `lelPolicy` block isn't tied to the builders' route, and the "exactly one" count can be bypassed
`docs/projects/let-em-loose/1318-call-log-check.sh:16`

Any line reading exactly `lelPolicy:` counts, at any depth. Other valid spellings aren't counted at all.

- **Trigger:** a second route, or a `lelPolicy` header that carries a comment or uses inline `{…}` form.
- **Scenario (executed):** I wrote the builders' route as `lelPolicy: # builders` with no `callLog`, and added a second route with the matching one.
  - The check returns 0, but the gateway's parser reports no `callLog` on the builders' route.
- **Also accepted (executed):**
  - a second block written `lelPolicy: {…}`
  - `lelPolicy` under an unrelated `metadata:` key
  - `lelPolicy` text inside a `description: |` block
  - a second `"callLog":` written with a quoted key
- **Result:** the same wrong or missing witness as finding 1. It also makes the "exactly one `lelPolicy` block" promise false in the script header, `1318-toy-run.md:41` and the change fragment.
- **Correction:** parse the YAML properly and read `policies.lelPolicy.callLog` on the `/v1/messages` route bound to port 18412. If it stays in awk, refuse every `lelPolicy` or `callLog` mention that isn't in the one supported form, and check the parent path.
- **Regression tests:** the two-route config and each accepted form above, expecting refusal.

### 3. P2: the runbook promises a count note that orch doesn't post
`docs/projects/let-em-loose/1318-toy-run.md:41`

- **Claim:** the findings include "the ACP-versus-gateway count note (D1126)".
- **Scenario (source-traced):** an operator following the runbook gets no such note.
  - `witness.rs:8` says the ACP mismatch evidence "is a later PR".
  - `acp-tools.jsonl` is written in `live.rs`, but no code reads it. Its change fragment says "capture only".
- **Correction:** drop the claim, or land the comparison first and make the script's pre-flight check that it is merged. A witness test should assert the note if it is added.

### 4. P2: the runbook misstates what the gateway refuses
`docs/projects/let-em-loose/1318-toy-run.md:41`

- **Claim:** the directory must be "private, empty … the gateway refuses to start otherwise".
- **Scenario (executed):** `CallLogs::open`, the gateway's startup check, accepted a directory with mode 0777 and a stray file in it. It also deliberately resumes an existing `route.jsonl`.
- **Result:** an operator relying on this could leave the call log world-writable without any warning.
- **Correction:** list the real refusals: relative, missing, a symlink, unwritable, shared with another route, inside `dir` or `factory`, or a bad `route.jsonl`. State private and empty as the operator's job, or have the pre-flight check them, with a 0777 fixture and a non-empty fixture.

### 5. P2: several fixtures don't test the condition they name
`docs/projects/let-em-loose/1318-call-log-check.test.sh:20-28`

I removed one guard at a time, and the suite stayed green each time (executed):

| Guard removed | Why the fixture misses it |
|---|---|
| `blocks == 1` | Both blocks have a `callLog`, so the `calls` count refuses first. |
| Leaving the block (`inb = 0`) | The other mapping comes only before `lelPolicy`, never after. |
| `!bad` | The nested case has no direct `callLog`, so `calls` is 0 anyway. |
| Quoted-only value | The value is `/tmp/x`, which fails the path comparison anyway. |
| Either absolute-path check | `cl` doesn't resolve to the target from the test's working directory. |

**Correction:** make each fixture valid except for the one condition it names. For example, use the matching path unquoted, put a sibling mapping after `lelPolicy`, and run the relative cases from `$W`.

## Optional improvements
- `callLog: "/path" # note` is valid YAML but is refused, and the message doesn't mention the comment.
- The symlink fixture accepts a `callLog` that is itself a symlink, which the gateway refuses at startup.

## Checks

| Check | Result |
|---|---|
| `changes.py check` | Pass, 1587 fragments |
| `1318-call-log-check.test.sh` | Pass, 15 of 15 |
| `1318-toy-verdict.test.sh` | Ran; I saw only its last lines (all ok), not its exit status |
| `bash -n 1318-toy-run.sh`, `git diff --check` | Clean |
| `agentgateway-config` tests (scratch copy) | Pass, 79 plus my probe |
| `agentgateway-mcp` `call_logs` tests (scratch copy) | Pass, 7 plus my probe |
| `rusty_orch` witness tests (scratch copy) | Pass, 30 |

- **Ruled out:** with `TOY_CALL_LOG` unset, `CLARGS` stays empty and the launch arguments don't change (source-traced).
- **Tests at the base:** the new test can't run there because neither the helper nor the feature exists.
- **Clippy:** not run, because the PR changes no Rust.

## Validation gaps
- I didn't see GitHub CI for this head.
- The full toy run wasn't executed. It needs the BaileyAi host, a live gateway and a paid run.
- `shellcheck` isn't installed here.
- I couldn't check D1126, D1136 or D1137 in the repository, so the claim that D1137 approved this run is unverified.
- The pre-flight reads the config file, not what the running gateway loaded. An edit without a restart would go unnoticed, and nothing in the PR covers that.
