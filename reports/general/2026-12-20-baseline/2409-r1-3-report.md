<!-- general/2409-r1 run 3, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 124 s, 575761 tokens, $1.12 -->

# Review: Rusty-Mill/rusty_mill PR 2409

- **Base SHA:** `86f509b8bb6c1030661521a1a8c5e81fbff58ef8`
- **Reviewed head SHA:** `98812be18a1f02432564b0782a4e7dc269d82150` (the fetched PR ref matches it)
- **Verdict: changes required**

**Scope:** The base is not an ancestor of the head; the merge base is `502933c9a`. In the base-to-head diff, the deleted mmdb fragment and the `phase-m.md` revert are only #2395 landing on the base, not this PR's work. `git merge-tree` merges cleanly. The PR itself changes three files: the toy-run script, its runbook and a change fragment.

## Blocking findings

### 1. P1: the pre-flight passes when the call-log directory doesn't exist, even when the two paths differ
`docs/projects/let-em-loose/1318-toy-run.sh:72`

**Trigger:** a mistyped or never-created path, or a config edited without restarting the gateway.

**Failure scenario (executed, using the head's lines 68–75):**

| Config `callLog` | `TOY_CALL_LOG` | Result |
|---|---|---|
| `/nope/a/calls` | `/absent/b/calls` | Passes with `--call-log /absent/b/calls`. `readlink -f` prints nothing when a parent is missing, so empty equals empty. |
| `<dir>/ghost`, not created | the same path | Passes |
| a regular file | the same path | Passes |

- The gateway would refuse to start on such a directory. However, the script reads only the config file and checks that the service is active, and the gateway loads its config only at start.
- A gateway started before the edit therefore passes while logging nothing.
- I ran orch's `findings()` on a missing directory. It returns `witness: call log has no directory for this token, count 0`.
- The paid run would then post "count 0" on the claim, which looks the same as a real no-calls result.
- This contradicts the script comment, the runbook ("the script stops if it doesn't match") and the change fragment.

**Required correction:**
- Require `[ -d "$TOY_CALL_LOG" ]`.
- Resolve both paths, and refuse if either fails or is empty.
- Establish that the running gateway opened the log. It creates `route.jsonl` at startup (executed), so require that file. To rule out a stale one, also compare the service start time with the config's modification time.

**Regression test:** different paths with missing parents, a missing directory, a regular file, and a directory without `route.jsonl` must each stop.

### 2. P1: the check accepts a `callLog` key that isn't `lelPolicy.callLog`
`docs/projects/let-em-loose/1318-toy-run.sh:71`

**Trigger:** the key is put under the wrong mapping or on another route.

**Failure scenario:**
- The `sed` matches `callLog:` at any depth. With `notLel: {callLog: "<dir>"}` beside a `lelPolicy` that has none, the pre-flight passes (executed).
- The gateway deliberately accepts unknown fields (`agentgateway-config/src/lib.rs:25`, and the test `unknown_fields_are_tolerated_not_fatal`). It would start and log nothing (source-traced).
- The result is the same false "count 0" on the claim.

**Required correction:** read the exact key path on the route that serves `127.0.0.1:18412`, and refuse if it is absent or ambiguous.

**Regression test:** `callLog` under a sibling mapping, or only on another route, must stop.

### 3. P2: the runbook promises an ACP-versus-gateway count note that the head doesn't post
`docs/projects/let-em-loose/1318-toy-run.md:41`

**Trigger:** any run with `TOY_CALL_LOG` set.

**Failure scenario (source-traced):**
- `witness::run` posts only what `findings()` returns: session heads, denials, and unreadable, none or overflow notes.
- `acp-tools.jsonl` is written (`builder/live.rs:495`), but nothing in `crates/` reads it.
- `witness.rs:8` says "the ACP mismatch evidence is a later PR".
- The one approved run would be spent without producing the promised comparison.

**Required correction:** remove the claim, or land the count note first and have the pre-flight check for it, as the script does for its other prerequisites.

**Regression test:** if the note is implemented, a witness test that expects it. If the text is removed, none is needed.

### 4. P2: the runbook misstates what the gateway enforces
`docs/projects/let-em-loose/1318-toy-run.md:41`

**Trigger:** an operator relies on "a private, empty directory; the gateway refuses to start otherwise".

**Failure scenario (executed):**
- `CallLogs::open` accepted a mode `0777` directory that already held a file, and accepted it again on reopening.
- An operator could leave the log directory open to other users, believing the gateway would have refused it.
- The directory also stops being empty once the gateway starts, because it creates `route.jsonl`.

**Required correction:** state the real rules. The directory must exist, be absolute, writable and not a symlink, not be shared with another route, and sit outside `dir` and `factory`. Any existing `route.jsonl` must verify. Give "private" as operator advice, such as `chmod 700`.

**Regression test:** none for a wording fix. If privacy should be enforced, add a gateway test that refuses `0777`.

### 5. P2: the new pre-flight has no test
`docs/projects/let-em-loose/1318-toy-run.sh:68-75`

**Failure scenario (source-traced):** the PR adds no tests, and CI runs only `1318-toy-verdict.test.sh`, which doesn't cover this block. Removing the comparison, or dropping `CLARGS` from `launch`, would leave CI green.

**Required correction:** move the check into a sourced helper, as `1318-toy-verdict.sh` does, and add its fixture test to `ci.yml`. Cover the unset, matching and mismatching cases, the cases in findings 1 and 2, and that `--call-log` reaches the builder arguments.

## Optional improvements

- Print the chosen call log, or "off", before the `RUN` prompt. A variable set outside tmux can be lost if a tmux server is already running, and the run would then silently have no witness.
- Show the full command in the runbook, with `TOY_CALL_LOG` inside the tmux string.
- Say that the value must be double-quoted with no trailing comment. Unquoted or commented YAML is valid, but the script stops and reports it as "unset".
- Print any `witness:` lines from `builder-*.err` during read-back. A skipped or failed witness currently leaves no trace in the final verdict.

## Checks performed

| Check | Result |
|---|---|
| `python3 .github/scripts/changes.py check` | Pass, 1587 fragments |
| `bash -n` on the script | Pass |
| `1318-toy-verdict.test.sh` | Pass, exit 0 |
| Pre-flight probes, 12 cases | Good, unset, mismatched and relative cases behave correctly; 4 cases wrongly pass (findings 1 and 2) |
| `rusty_orch` witness tests in a scratch copy | 31 passed, including my probe |
| `agentgateway-mcp` `call_logs` tests in a scratch copy | 8 passed, including my probe |

**Ruled out:**
- **Unset variable:** adds no arguments, so the run is unchanged.
- **Flag name and absolute-path rule:** both match orch's parser.
- **Persistence, replay and authority:** the PR doesn't change these. orch revokes the token before reading the log.

## Validation gaps

- **Decisions:** D1126, D1136 and D1137 appear only as citations in the repository, and I had no access to remind-me. I couldn't confirm their content or that D1137 approves this run.
- **Usefulness of the run:** the shipped `claude-gateway.yaml` has only a `/v1/messages` AI route, while session logs are written for MCP `tools/call`. With that config alone, I'd expect every session to report count 0. Please confirm that BaileyAi's installed config has an MCP route the builders use, or that count 0 is the intended result.
- **Not run:** the full script (it needs BaileyAi and a paid run), clippy and the full crate suites (no Rust changed), and shellcheck (not installed).
- **Not seen:** CI and `required-gate` results for this head.
