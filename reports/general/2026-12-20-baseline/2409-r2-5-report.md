<!-- general/2409-r2 run 5, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 101 s, 483391 tokens, $1.03 -->

# Review: Rusty-Mill/rusty_mill PR 2409

- **Base:** `86f509b8bb6c1030661521a1a8c5e81fbff58ef8`
- **Reviewed head:** `86b9c264bd1d997b80a83f478453f7b74b367f71`, confirmed equal to `pull/2409/head`
- **Verdict: changes required**

The base is two commits ahead of the merge-base (`502933c9a`). The apparent deletion of the mmdb fragment and the `phase-m.md` revert in the two-dot diff come from that gap, not from this PR. The PR itself changes six files.

## Prior findings

| ID | Status at head | Evidence |
|---|---|---|
| K1 | **Fixed** | Two paths that can't be resolved are now refused (executed). With the exit-status, empty-value and `-d` guards all removed, the "does not resolve" fixture goes red. |
| K2 | **Reported case fixed, related hole remains** | `callLog` under another mapping is refused whether that mapping comes before or after `lelPolicy` (executed). The parser can still certify a path that isn't the `callLog` value (finding 1), and the "after" case has no fixture (finding 2). |

## Blocking findings

### 1. P1: the pre-flight accepts a path found only in a YAML comment, and miscounts `lelPolicy` blocks
**Location:** `docs/projects/let-em-loose/1318-call-log-check.sh:15` and `:20`

**Trigger:** a hand-edited gateway config with a trailing comment, or a second `lelPolicy` in another form.

Line 20 takes the last quoted string on the line, not the value after `callLog:`. Line 15 counts only a bare `lelPolicy:` header. I ran each case with `TOY_CALL_LOG=/…/cl` and compared it with PyYAML:

| Config | Actual YAML value | Check |
|---|---|---|
| `callLog: "/…/other" # was "/…/cl"` | `/…/other` | **accepts** |
| `callLog: # "/…/cl"` | null, so logging is off | **accepts** |
| `callLog: /…/other # "/…/cl"` | `/…/other` | **accepts** |
| Two routes, the second headed `lelPolicy: # b` with another directory | two blocks | **accepts** |
| Two routes, the second `lelPolicy: {dir: /x, callLog: "/…/other"}` | two blocks | **accepts** |
| `lelPolicy:` and `callLog:` inside a `notes: \|` text block | no policy at all | **accepts** |

**Impact (source-traced):** the paid run starts with `--call-log` pointing at a directory the gateway doesn't write to. `findings_within` in `witness.rs` treats a missing token directory as "call log has no directory for this token, count 0". That is posted on the claim as a host finding, so it is false evidence from a run that isn't meant to be repeated. It also makes these claims untrue:
- the script header: "Anything missing, ambiguous, mis-scoped … fails closed"
- the change fragment: "unresolved, missing, ambiguous or mis-scoped values fail closed"
- the "exactly one" wording in the runbook

**Required correction:**
- Match the whole line, for example `^ *callLog: +"[^"]+" *$`, and refuse any other form.
- Refuse any non-comment line that mentions `lelPolicy` but isn't the one supported header.
- Refuse block scalars, or parse the file with a real YAML parser and check the full `binds/listeners/routes/policies` path.

**Regression tests:** add each row above as a must-refuse fixture. All six are accepted today.

### 2. P2: the fixtures don't protect the scoping guards this commit adds
**Location:** `docs/projects/let-em-loose/1318-call-log-check.test.sh:20-23`

I removed each guard in turn, and the suite still passed (executed):

- **`inb && n <= base { inb = 0 }`** (the end-of-block rule, central to K2). "callLog under another mapping" puts the other mapping *before* `lelPolicy`, so it never reaches this rule. With the rule removed, a sibling mapping *after* `lelPolicy` is accepted.
- **`blocks == 1`.** The "two lelPolicy blocks" fixture also has two `callLog` values, so `calls == 1` is what refuses it.
- **`!bad`.** The nested fixture has no direct `callLog`, so `calls == 1` refuses that too.

**Required correction:** add three must-refuse fixtures:
- `lelPolicy` without `callLog`, followed by a same-indent sibling mapping that has one
- two `lelPolicy` blocks where only one has `callLog`
- one direct `callLog` plus one nested `callLog`

Each should go red when its guard is removed.

### 3. P2: the runbook misstates what the gateway enforces
**Location:** `docs/projects/let-em-loose/1318-toy-run.md:41`

**Trigger:** an operator relies on the runbook when preparing the directory.

It says "a private, empty directory; the gateway refuses to start otherwise". `CallLogs::open` (`agentgateway-mcp/src/call_logs.rs:150`) checks neither condition: it never looks at the directory's mode or whether it is empty. It deliberately resumes an existing `route.jsonl` (source-traced). A shared or already used directory therefore starts normally, and the new pre-flight accepts a non-empty one too (executed).

**Required correction:** state the real rules. The directory must be absolute, existing, writable, not a symlink, not shared with another route, and not inside `dir` or `factory`. Any existing `route.jsonl` must verify. Present "private, empty" as advice, or enforce it in the pre-flight with fixtures for a non-empty and a group-readable directory.

### 4. P2: nothing tests the `TOY_CALL_LOG` wiring
**Location:** `docs/projects/let-em-loose/1318-toy-run.sh:69-73` and `:257`

**Trigger:** any later edit to these lines.

The tests cover only `toy_call_log_ok`. Dropping `"${CLARGS[@]}"` from `launch`, or the `|| die`, would leave CI green (source-traced). The pre-flight block works today: unset adds no arguments, a match adds `--call-log <dir>`, and a mismatch stops (executed on the extracted block).

**Required correction:** move the argument building into the sourced helper and test the unset, match and mismatch cases. Also assert that `launch` passes the arguments on.

## Optional improvements
- A `callLog` that is itself a symlink is accepted, and a fixture requires that. The gateway refuses to start with one. Consider refusing a symlink on the config side while still allowing `TOY_CALL_LOG` to be one.
- The check reads the config on disk, not what the running gateway loaded. A config edited without a restart passes. Consider comparing the file's modification time with the service start time.
- A valid `callLog: "/dir" # note` is refused with a message that doesn't mention the comment.

## Checks performed

| Check | Result |
|---|---|
| `1318-call-log-check.test.sh` at head | pass, 15 of 15 |
| Same test at base | fails, because the helper doesn't exist there |
| `1318-toy-verdict.test.sh` | ran and its last lines were `ok`; I did not capture its exit status |
| `bash -n 1318-toy-run.sh` | pass |
| `python3 .github/scripts/changes.py check` | pass, 1587 fragments |
| `git diff --check` from the merge-base | clean |
| Parser probes, guard-removal runs, pre-flight block probe | run in scratch copies; results above |

## Validation gaps
- **CI and PR text:** I couldn't see the CI status, `required-gate` or the PR description. The sandbox denied access to `api.github.com`.
- **Decisions:** D1126, D1136 and D1137 appear in the repository only where this PR cites them. I couldn't confirm that D1137 approved this run.
- **Not run:** `shellcheck` isn't installed. I didn't run cargo tests or clippy because the PR changes no Rust. The full toy run needs the BaileyAi host and makes paid calls.
- **YAML comparison:** I used PyYAML, not the gateway's `serde_yaml`, and did not load the probe configs in the gateway.
