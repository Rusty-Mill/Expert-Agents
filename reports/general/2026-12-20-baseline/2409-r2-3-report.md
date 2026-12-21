<!-- general/2409-r2 run 3, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 140 s, 664744 tokens, $1.08 -->

## Review: Rusty-Mill/rusty_mill #2409

- **Base:** `86f509b8bb6c1030661521a1a8c5e81fbff58ef8`
- **Reviewed head:** `86b9c264bd1d997b80a83f478453f7b74b367f71`. The fetched `pull/2409/head` matches.
- **Verdict: changes required**

The two-dot diff appears to delete the phase-M decision and its fragment. That is base drift, not this PR: the merge base is `502933c9a`, and a simulated merge into the base keeps both files and changes only the PR's six.

### Prior findings
| | Status | Evidence |
|---|---|---|
| **K1** | **Fixed** | Both `readlink` results are now checked, and the directory must exist. With `readlink` stubbed to fail, or to return nothing, the check refuses (executed). Two unresolvable-path fixtures go red against the old logic. |
| **K2** | **Partly fixed** | `callLog` under a sibling mapping, or nested deeper, is now refused, and both fixtures go red against the old logic. The `lelPolicy` mapping itself is still matched at any depth (finding 2). |

### Blocking findings

**1. P1: a path in a trailing comment is accepted as the `callLog` value** (`1318-call-log-check.sh:20`)
- **Cause:** the regex takes the last quoted string on the line, not the YAML value.
- **Trigger:** the `callLog` line ends in a quoted path inside a comment.
- **Failure (executed):** with `TOY_CALL_LOG=/cl`, both of these return 0:
  - `callLog: "/other"  # was "/cl"`. The gateway's own parser reads `/other`.
  - `callLog:  # "/cl"`. The gateway reads `None`, so logging is off.
- **Impact:** the paid run, approved only once, starts with orch reading the wrong directory. The witness then posts "no directory for this token, count 0" on the claim, which is false evidence. The old anchored `sed` refused both lines, so this is a regression from 98812be1.
- **Fix:** match the whole line, `^ *callLog: *"[^"]*" *$`, and refuse anything else.
- **Regression tests:** both lines above, each expecting refusal.

**2. P1: `lelPolicy` is accepted outside `routes[].policies` (K2 remainder)** (`1318-call-log-check.sh:15`)
- **Trigger:** the only `lelPolicy:` block is in the wrong place.
- **Failure (executed):** the check returns 0 when the block is directly under a route, under an unrelated top-level key, or inside a `note: |` block scalar. For the route-level case, the gateway's `Config::from_yaml` and `validate` both succeed with `callLog=None`, because unknown fields are tolerated.
- **Impact:** the run starts with a witness although the gateway logs nothing.
- **Fix:** check the real key path, `binds[].listeners[].routes[].policies.lelPolicy`. A real YAML parser or the gateway's own config parser would be safer than more awk, and would also cover findings 1 and 3.
- **Regression tests:** one fixture per misplacement.

**3. P1: a second `lelPolicy` block goes uncounted if written differently** (`1318-call-log-check.sh:15`)
- **Trigger:** a second route uses `lelPolicy: # messages` or `lelPolicy: {dir: "/x"}`.
- **Failure (executed):** the check returns 0. YAML resolves the two routes to `['/cl', None]`, and the gateway's parser gives the same for the comment form.
- **Impact:** this breaks the "exactly one `lelPolicy` block" promise in the script header, the run doc and the change fragment. Calls through the second route are not logged.
- **Fix:** count every form of the key, or refuse any `lelPolicy` line that isn't the supported form.
- **Regression tests:** both forms, expecting refusal.

**4. P2: the run doc makes two false claims** (`1318-toy-run.md:41`)
- **"Including the ACP-versus-gateway count note (D1126)":** no such note exists at head or base. `witness.rs` posts only head, denial and error notes. `acp-tools.jsonl` is written but never compared; its own fragment says "capture only". An operator would wait for a finding that never comes (source-traced).
- **"A private, empty directory; the gateway refuses to start otherwise":** `CallLogs::open` checks neither privacy nor emptiness. It creates `route.jsonl` at startup and resumes it later, so the directory is not empty by pre-flight. The gateway's resume test passes (executed).
- **Fix:** drop the count-note claim, or land that feature first. State the real rules: absolute, existing, writable, not a symlink, not shared with another route, and not inside `dir` or `factory`.
- **Regression test:** none practical for prose. The gateway's `call_logs` tests already cover the real rules.

**5. P2: several fixtures don't test the condition they name** (`1318-call-log-check.test.sh:23-28`)
- **Failure (executed by mutation):** the suite stays green after removing any one of these:
  - the absolute-path guard on the directory argument
  - the absolute-path guard on `callLog`
  - the `blocks == 1` condition
  - the `!bad` condition
- It also stays green if unquoted values are accepted.
- **Why:** the "unquoted" fixture uses `/tmp/x`, which differs from the target directory anyway. The "two blocks" fixture also has two `callLog` lines. The relative-path cases fail on the later comparison.
- **Fix:**
  - Use `callLog: $W/cl` unquoted.
  - Give only one of the two blocks a `callLog`.
  - Run the relative cases from inside `$W`.
  - Add a case with both a direct and a nested `callLog`.

**6. P2: nothing tests the launcher wiring** (`1318-toy-run.sh:69-74, 257`)
- **Failure (source-traced):** no test or CI step runs this code. Deleting `"${CLARGS[@]}"` from `launch`, or the `|| die`, leaves everything green. The first would silently run without the witness.
- **Fix:** move the argument building into the sourced helper. Test that unset gives no arguments, a valid value gives exactly `--call-log DIR`, and a refused value stops the script.

### Optional improvements
- The check reads the config on disk, not what the running gateway loaded. If `callLog` was added without a restart, the check passes and nothing is logged. Requiring `$TOY_CALL_LOG/route.jsonl` to exist would catch most cases.
- A symlinked `callLog` is accepted and has a passing fixture, but the gateway refuses symlinks at startup.
- `callLog: "/cl" # note` is valid but refused. That is safe, though the error could mention comments.

### Checks performed
| Check | Result |
|---|---|
| `1318-call-log-check.test.sh` | Pass, 15/15. At base the script and test don't exist; against the old logic, 4 fixtures go red. |
| `1318-toy-verdict.test.sh` | Pass |
| `changes.py check` | Pass, 1587 fragments |
| `bash -n` on the `1318-*.sh` scripts | Pass |
| `agentgateway-config` tests matching `lel_policy` | Pass, 3 |
| `agentgateway-mcp` tests matching `call_logs` | Pass, 7 |
| `rusty_orch` tests matching `call_log` | Pass, 2 |
| Scratch probe of findings 1–3 against the gateway's config parser | Confirmed as described |

`--call-log` exists in `rusty_orch` and requires an absolute path. With `TOY_CALL_LOG` unset, the launch arguments are unchanged (source-traced).

### Validation gaps
- **CI:** I did not see the hosted results or `required-gate` for this head.
- **Lint:** `shellcheck` is not installed here. I skipped clippy because the PR touches no Rust.
- **awk:** I tested only with gawk, not mawk.
- **End to end:** I did not run the toy run itself. It needs the BaileyAi host and is paid.
- **Decisions:** I could not check D1126, D1136 or D1137. Their text isn't in the repository and I had no remind-me access.
- **PR description:** I had no access to it, so its claims are unchecked.
