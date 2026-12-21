<!-- general/2409-r1 run 2, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 151 s, 642658 tokens, $1.25 -->

# Review: Rusty-Mill/rusty_mill PR 2409

- **Base:** `86f509b8bb6c1030661521a1a8c5e81fbff58ef8`
- **Reviewed head:** `98812be18a1f02432564b0782a4e7dc269d82150`. The fetched PR ref matches it.
- **Verdict:** **changes required**

The base is two commits ahead of the merge-base `502933c9a`. The two-dot diff therefore appears to delete the mmdb phase-M fragment and edit `phase-m.md`. A trial merge onto base changes only the three toy-run files, so nothing is reverted and this is not a finding.

## Blocking findings

### 1. P1: the `TOY_CALL_LOG` pre-flight passes when the gateway is not logging to that directory
`docs/projects/let-em-loose/1318-toy-run.sh:69-75`

**Trigger:** a wrong or missing directory, a misplaced key, or a config edited without restarting the gateway.

The check only compares two `readlink -f` strings. It never establishes that the directory exists, that the key is under `lelPolicy`, or that the running gateway opened it. I ran lines 68-75 extracted verbatim:

| Config `callLog` | `TOY_CALL_LOG` | Result | Label |
|---|---|---|---|
| `/nope/a/x` | `/missing/b/y` (different; parents missing) | **Passes.** Both `readlink -f` calls fail with empty output, so `"" = ""`; the exit statuses are never read. | executed |
| `<tmp>/nodir` | same path, does not exist | **Passes** | executed |
| a regular file | same file | **Passes** | executed |
| `callLog` as a sibling of `lelPolicy` | same directory | **Passes.** `agentgateway --check` says the config is valid and the gateway starts, but it ignores the key and leaves the directory empty. | executed |
| correct, but added after the gateway started | same directory | **Passes.** Pre-flight reads the file and `is-active`, not what the process loaded. | source-traced |

**Consequence (source-traced):** the paid run goes ahead. `witness.rs` maps a missing token directory to "call log has no directory for this token, count 0" and posts that on the claim. "Logging was never on" then looks the same as "no calls were made", on a run the runbook says not to repeat.

**Required correction:**
- Require `TOY_CALL_LOG` to be an existing directory, and refuse if either `readlink` fails or returns nothing.
- Read `lelPolicy.callLog` from the builder route by its key path, not at any depth.
- Require evidence that the running gateway opened the directory. It creates `route.jsonl` there at startup, so check for that file, and check that the service started after the config was last changed. `route.jsonl` alone can be left over from an earlier start.

**Regression test:** move the check into a sourced function, as `1318-toy-verdict.sh` does. Add fixtures for every row above, which must STOP, plus one matching directory that must pass.

### 2. P2: the runbook promises an ACP-versus-gateway count note that does not exist
`docs/projects/let-em-loose/1318-toy-run.md:41`

**Trigger:** any run with `TOY_CALL_LOG` set.

- The text says orch posts findings "including the ACP-versus-gateway count note (D1126)".
- At this head, `builder/witness.rs` posts only session heads, denials, and unreadable, none or overflow notes. Its header says "the ACP mismatch evidence is a later PR (Q92)".
- `acp-tools.jsonl` is written in `builder/live.rs`, but no non-test code reads it. Its fragment says "capture only".

**Failure scenario (source-traced):** the owner approves and spends the run expecting a comparison that is never posted.

**Required correction:** remove the claim and say the sidecar is only captured, or land the comparison first. If it lands, its regression test should assert that the count note is posted.

### 3. P2: "a private, empty directory; the gateway refuses to start otherwise" is false
`docs/projects/let-em-loose/1318-toy-run.md:41`

**Trigger:** following the runbook with a shared or already used directory.

**Failure scenario (executed):** I started the real gateway with `callLog` set to a mode-0777 directory holding a stale file and a stale subdirectory. It started and kept running, and did so again on a second start. It has to accept a non-empty directory, because it creates and later resumes `route.jsonl` there. An operator relying on this sentence gets no protection from a world-writable witness directory.

**Required correction:** state what is actually refused: a directory that is missing, relative, a symlink, unwritable, shared with another route or inside the policy directories, or one with an untrustworthy `route.jsonl`. If private or empty is a real requirement, the script must check it, with a 0777 fixture that must STOP.

### 4. P2: the new behaviour has no test
`docs/projects/let-em-loose/1318-toy-run.sh:66-75,259`

**Trigger:** any later edit to this block or the launch line.

CI runs only `1318-toy-verdict.test.sh`, which does not touch this block. Deleting the check, or dropping `"${CLARGS[@]}"` from the launch, turns nothing red (source-traced).

**Required correction:** the fixtures from finding 1, wired into `ci.yml` beside the verdict test. Also assert that `--call-log <dir>` reaches the launch arguments when set and is absent when unset.

The change fragment also needs a correction once finding 1 is fixed. "Pre-flight stops unless the gateway's `lelPolicy.callLog` is that same directory" is untrue at this head.

## Optional improvements

- Valid YAML such as an unquoted path or a trailing comment safely stops the run, but the message says `callLog` is `'unset'`. Say that a double-quoted value with no trailing comment is required.
- Print any `witness:` lines from `builder-*.err` in the read-back. Witness failures are stderr-only and never change the verdict.

## Promises that held

- **Unset:** no extra arguments are passed, including under `set -u` (executed).
- **Matching directory:** `--call-log <dir>` is produced (executed) and `launch` passes it to both builders (source-traced).
- **Refusals:** a relative path, an existing but different directory, an absent or commented-out key, a missing config file, and two `callLog` lines all STOP (executed).
- **Ordering:** the check runs before anything is built, created or paid (source-traced).
- **Persistence:** the change stores no new state.

## Checks performed

| Check | Result |
|---|---|
| `changes.py check` | pass, 1587 fragments |
| `test_changes.py` | pass |
| `bash -n 1318-toy-run.sh` | pass |
| `git diff --check` from the merge-base | pass |
| `1318-toy-verdict.test.sh` | printed `OK`, but does not cover this change |
| `cargo test -p rusty_orch witness` | 30 passed |
| `cargo test -p rusty_orch call_log` | 2 passed |
| `cargo test -p agentgateway-mcp call_logs` | 7 passed |
| Gateway built from head and started against four `callLog` configs | results above; a missing directory was correctly refused |

I did not run clippy or full crate suites, because no Rust changed.

## Validation gaps

- **The witness may have nothing to read.** orch starts builders with `mcpServers: []`, and the shipped gateway config has only the `/v1/messages` AI route. `callLog` records only MCP `tools/call`. With that setup, even a correct run would post "count 0". I can't see BaileyAi's live config, so the owner should confirm this is worth the paid run.
- **D1126, D1136 and D1137** are not in the repository, and I had no remind-me access. I could not verify the "one run D1137 approved" claim.
- **CI and `required-gate`** status for this head was not visible to me.
- **`shellcheck`** is not installed here.
- **The full script** was not run end to end. It needs the live host and paid calls.
