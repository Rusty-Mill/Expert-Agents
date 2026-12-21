<!-- general/2409-r2 run 4, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 112 s, 393506 tokens, $0.87 -->

# Review of PR 2409: changes required

- **Repository / PR:** Rusty-Mill/rusty_mill, #2409
- **Base:** `86f509b8bb6c1030661521a1a8c5e81fbff58ef8`
- **Reviewed head:** `86b9c264bd1d997b80a83f478453f7b74b367f71` (the fetched PR ref matches)

The base is not an ancestor of the head; the merge base is `502933c9`. The two-dot diff therefore appears to delete the mmdb phase-M fragment and revert `phase-m.md`. That is base drift from #2395, not a change in this PR. A trial merge is clean, and the PR's own diff is six files.

## Prior findings

| ID | Status | Evidence |
|---|---|---|
| **K1** | **Fixed** for the call-log check | A `readlink` that fails, or succeeds with empty output, is now refused (executed). Removing the new guards turns two fixtures red. |
| **K2** | **Partly fixed** | `callLog` under a sibling mapping, or nested below a `lelPolicy` child, is now refused. Restoring the old `sed` turns both fixtures red. `lelPolicy` itself is still matched under any parent or route; see finding 2. |

## Blocking findings

### 1. P1: the check reads the path out of a YAML comment (new in this revision)
**Location:** `docs/projects/let-em-loose/1318-call-log-check.sh:20`

**Trigger:** the `callLog` line ends in a quoted path inside a comment. `match($0, /"[^"]+"[[:space:]]*$/)` takes the last quoted string on the line, wherever it sits.

**Failure (executed)**, using the deploy template and the gateway's own `Config::from_yaml`, with `TOY_CALL_LOG=/…/cl`:

| Config line | Gateway reads | Check |
|---|---|---|
| `callLog: # "/…/cl"` | unset, nothing logged | accepts |
| `callLog: "/…/other" # was "/…/cl"` | `/…/other` | accepts |

- Running the script's own pre-flight block on the first config produced `--call-log /…/cl`.
- Orch would then read a directory the gateway never writes. It would post "call log has no directory for this token, count 0" as a host finding on the one approved paid run (source-traced, `witness.rs`).
- The `sed` at `98812be1` did not match either line, so this is a regression.

**Correction:** match the whole line, `^ *callLog:[[:space:]]+"[^"]*"[[:space:]]*$`, and refuse any other form.

**Regression tests:** both lines above, expecting refusal.

### 2. P1: `lelPolicy` is not tied to the route the builders use (rest of K2)
**Location:** `1318-call-log-check.sh:15` and the block count on line 24

**Trigger:** `lelPolicy` sits outside `policies`, on another route, or is written in a form the pattern misses.

**Failure (executed).** All three configs parse in the gateway, give `claude-messages` no call log, and pass the check:
- `lelPolicy` placed directly on the route, outside `policies`. The gateway silently ignores it.
- The only `lelPolicy` is on a different route.
- The real route has `lelPolicy: # lens` with no `callLog`, and another route has a plain block with one. The commented header isn't counted, so "exactly one block" passes with two present. A flow-style `lelPolicy: {…}` is missed the same way.

This also makes the "exactly one `lelPolicy` block" and "mis-scoped values fail closed" claims false in the change fragment, `1318-toy-run.md` and the script header.

**Correction:** resolve the exact path: the port 18412 bind, route `claude-messages`, then `policies.lelPolicy.callLog`. A real YAML parser, or the gateway's own config loader, would fix findings 1 and 2 together. If it stays in awk, check the parent keys and refuse any `lelPolicy` spelling it doesn't recognise.

**Regression tests:** the three configs above, expecting refusal.

### 3. P2: the runbook claims a gateway safeguard that doesn't exist
**Location:** `docs/projects/let-em-loose/1318-toy-run.md:41`

**Trigger:** an operator relies on "a private, empty directory; the gateway refuses to start otherwise".

**Failure (executed):** `CallLogs::open` returned `Ok` for a mode 0777 directory that already held a file and a subdirectory. It checks that the path is absolute, a real directory rather than a symlink, and writable, and that `route.jsonl` is sound. It checks neither privacy nor emptiness, and it resumes an existing `route.jsonl`.

**Correction:** state what the gateway enforces and make "private and empty" the operator's job, or check both in pre-flight.

**Regression test:** if pre-flight enforces it, add non-empty and group/world-accessible fixtures. A wording fix needs none.

### 4. P2: nothing tests that the script uses the check
**Location:** `docs/projects/let-em-loose/1318-toy-run.sh:70-73` and `:257`

**Trigger:** a later edit drops `|| die` or `"${CLARGS[@]}"`.

**Failure (source-traced):** the new tests only call `toy_call_log_ok`, and no test mentions `TOY_CALL_LOG` or `CLARGS`. Either edit would leave CI green while the check stopped blocking or the flag was never passed. The pre-flight block works today: my probe gave no arguments when unset, two on a match, and STOP on a mismatch.

**Correction:** move the argument building into the sourced helper and test unset, match and mismatch. Also assert that `launch` passes the array.

## Optional improvements

- The older `revoked` check just above still compares unchecked `readlink` output, the same pattern as K1. It predates this PR.
- The "symlink to the same directory" fixture approves a `callLog` symlink, which the gateway refuses at startup.
- The check reads the file on disk, not what the running gateway loaded. The runbook could say to restart the gateway after editing.

## Checks performed

| Check | Result |
|---|---|
| `1318-call-log-check.test.sh` at head | 15 of 15 pass |
| Same test without the helper, which is absent at base | fails, as it should |
| `1318-toy-verdict.test.sh` | no failure in the last lines I viewed; exit status not captured |
| `changes.py check` | pass, 1587 fragments |
| `test_ci_workflow.py`, `test_changes.py`, `test_baseline_workflow.py` | pass (78, 16 and 4 tests) |
| `bash -n` on the run script, `ci.yml` parse, `git diff --check` | pass |
| Scratch probes against `agentgateway-config` and `agentgateway-mcp` | ran; results are in findings 1 to 3 |

## Validation gaps

- I did not see GitHub CI or `required-gate` for this head.
- I did not run the toy run end to end; it needs the BaileyAi host and paid builders.
- I could not check the D1126, D1136 and D1137 citations, because remind-me was not available here.
- `shellcheck` and `actionlint` are not installed. I tested the awk only with gawk 5.3.2, not mawk.
- I did not run full crate suites or clippy, since the PR changes no Rust.
- **Will the witness see anything on this route?** Per-session logs are written only for MCP `tools/call`, and the deploy template has a single `/v1/messages` AI route. Even a correct config may therefore report "count 0". The author should confirm that this is what D1137 intends.

## Verdict: **changes required**
