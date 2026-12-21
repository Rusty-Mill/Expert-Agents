<!-- general/2409-r2 run 2, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 130 s, 450103 tokens, $1.09 -->

# Review: Rusty-Mill/rusty_mill PR 2409

- **Base:** `86f509b8bb6c1030661521a1a8c5e81fbff58ef8`
- **Reviewed head:** `86b9c264bd1d997b80a83f478453f7b74b367f71` (the fetched PR ref matches)
- **Verdict: changes required**

The base has moved past the branch point (`502933c9a`), so the two-dot diff appears to delete the phase-M fragment and revert `phase-m.md`. That isn't a finding: a trial merge into the base touches only this PR's six files.

## Prior findings

| ID | Status | Evidence |
|---|---|---|
| **K1**: unchecked `readlink` output | **Fixed** | *Executed.* With a stub `readlink` that fails, and one that succeeds with no output, the check returns 1. An unresolvable path and a missing directory are also refused. |
| **K2**: `callLog` accepted under a different mapping | **Partly fixed, still blocking** | `callLog` must now sit directly under a `lelPolicy:` line, but `lelPolicy` itself is matched at any depth. See finding 1. |

## Blocking findings

### 1. P1: the pre-flight accepts a `lelPolicy` the gateway ignores (K2 remainder)
`docs/projects/let-em-loose/1318-call-log-check.sh:15`

**Trigger:** the block is misplaced in a hand-edited config.

**Failure scenario** (*executed*): each of these returns 0 for the requested directory, although no route has a `policies.lelPolicy`:
- `lelPolicy` directly on the route, beside `policies`
- `lelPolicy` nested under `policies.urlRewrite`
- `lelPolicy` at the top level of the file
- the text `lelPolicy:` / `callLog: "…"` inside a `description: |` block scalar

The gateway tolerates unknown fields. A scratch test on `agentgateway-config` showed that the route-level form parses with `lel_policy == None` and no lint warning. The gateway therefore starts and logs nothing.

The script then spends the one approved paid run. The witness posts "call log has no directory for this token, count 0", which reads like evidence (*source-traced*, `witness.rs`).

**Correction:** certify the exact path `binds[].listeners[].routes[].policies.lelPolicy.callLog`, preferably with a real YAML parser or the gateway's own config crate. Refuse anything else.

**Regression tests:** the four configs above, each expecting refusal.

### 2. P1: the pre-flight can certify a directory that appears only in a comment
`docs/projects/let-em-loose/1318-call-log-check.sh:20`

**Trigger:** the old or alternative path is left in a trailing comment. The regex takes the last quoted string on the line, not the value.

**Failure scenario** (*executed*, with `TOY_CALL_LOG=/right`): all three lines return 0.

| Config line | What YAML reads |
|---|---|
| `callLog: "/wrong" # was "/right"` | `/wrong` (the gateway's config crate agrees) |
| `callLog: /wrong # not "/right"` | `/wrong` |
| `callLog: # "/right"` | null |

The gateway logs elsewhere, or nowhere, while orch reads `/right`. The previous head's anchored `sed` refused these lines, so this is a regression.

**Correction:** parse the value properly, or anchor the whole line as `^ *callLog: *"[^"]*" *$`.

**Regression tests:** the three lines above, expecting refusal.

### 3. P1: "exactly one `lelPolicy` block" is not enforced
`docs/projects/let-em-loose/1318-call-log-check.sh:15`

**Trigger:** a second route writes its block in another valid YAML form. Only a bare `lelPolicy:` line is counted.

**Failure scenario** (*executed*): both configs return 0.
- Route a names the right directory. Route b has `lelPolicy: {dir: "/x", callLog: "/wrong"}`.
- The real policy is written `lelPolicy: # lens` and names `/wrong`. A misplaced bare block names the right directory.

This breaks the promise in the change fragment, the runbook and the script header that ambiguous configs fail closed.

**Correction:** the parser fix in finding 1 covers this. Otherwise, refuse any `lelPolicy` or `callLog` occurrence that isn't in the supported form.

**Regression tests:** both configs, expecting refusal.

### 4. P2: several fixtures don't test the condition they name
`docs/projects/let-em-loose/1318-call-log-check.test.sh:23-25,28`

I removed each guard in a scratch copy, and the whole suite still passed (*executed*):

| Fixture | Why it proves nothing |
|---|---|
| two `lelPolicy` blocks (23) | Both blocks have a `callLog`, so the `calls == 1` check refuses it. Dropping `blocks == 1` goes unnoticed. |
| relative `callLog` (24) and relative directory (25) | `cl` doesn't exist in the working directory, so it is refused anyway. Dropping either absolute-path check goes unnoticed. |
| unquoted value (28) | The value is `/tmp/x`, a different directory. Accepting unquoted values goes unnoticed. |

**Correction:**
- Line 23: give only one of the two blocks a `callLog`.
- Lines 24 and 25: run from `$W`, so `cl` resolves.
- Line 28: use `$W/cl` unquoted.

Each fixture should go red when its guard is removed.

### 5. P2: the runbook promises a count note that doesn't exist
`docs/projects/let-em-loose/1318-toy-run.md:41`

It says orch posts findings "including the ACP-versus-gateway count note (D1126)".

**Failure scenario** (*source-traced*): at this head, `live.rs` writes `acp-tools.jsonl` and nothing in orch reads it. `witness.rs:8` says the mismatch evidence "is a later PR", and the sidecar's change fragment says "Capture only". An operator following this would spend the single run expecting a comparison that never appears.

**Correction:** remove the claim, or land the comparison first and make the script require it, as it does for its other prerequisites.

**Regression test:** if the comparison lands, a witness test asserting the count note is posted. Removing the claim needs no test.

### 6. P2: the runbook misstates what the gateway refuses
`docs/projects/let-em-loose/1318-toy-run.md:41`

It says "a private, empty directory; the gateway refuses to start otherwise".

**Failure scenario** (*executed*): in a scratch test, `CallLogs::open` accepted a mode-0777 directory containing an unrelated file. It also deliberately resumes an existing `route.jsonl`. An operator would wrongly rely on the gateway to catch a shared or reused directory.

**Correction:** describe the real checks (absolute, existing, not a symlink, writable, not shared between routes, not inside `dir` or `factory`). Alternatively, have the pre-flight enforce privacy and emptiness.

**Regression test:** if the pre-flight enforces it, fixtures for a 0777 directory and a non-empty one.

### 7. P2: nothing tests that the flag reaches the builders
`docs/projects/let-em-loose/1318-toy-run.sh:69-73,257`

**Failure scenario** (*source-traced*): the new tests call only `toy_call_log_ok`. Deleting `"${CLARGS[@]}"` from `launch`, or the `|| die`, leaves CI green, and the paid run goes ahead with no witness.

**Correction and test:** move the argument building into the sourced helper. Test that unset gives no arguments, a valid directory gives exactly `--call-log <dir>`, and a refused one stops. Also check that `launch` expands the array.

## Optional improvements

- Print whether the call log is on before the `RUN` prompt. A variable set outside `tmux new` may not reach an existing tmux server, and the run would then silently go without the log. Show `TOY_CALL_LOG=…` inside the quoted tmux command, as the walkthrough does for `TOY_TASK`.
- Refuse a `callLog` that is itself a symlink. The pre-flight accepts it and a fixture blesses it, but the gateway won't start with one.
- Two routes that each have a `lelPolicy`, only one with a `callLog`, are refused. That is safe and documented, but it could block a gateway that serves both messages and MCP.

## Checks

| Check | Result |
|---|---|
| `1318-call-log-check.test.sh` at head | Pass, 15 of 15 |
| Same test at base | Fails as expected; the helper doesn't exist there. Only "unreadable config" prints ok, because the missing function also returns non-zero. |
| Same fixtures against the 98812be1 logic | 4 go red, covering K1 and the original K2 case |
| `1318-toy-verdict.test.sh` | Ran; the tail I viewed showed no failed case, but I did not capture its exit status |
| `bash -n 1318-toy-run.sh` | Pass |
| `changes.py check` | Pass, 1587 fragments |
| `git diff --check` from the merge base | Clean |
| Scratch probes in `agentgateway-config` and `agentgateway-mcp` | Pass, confirming findings 1, 2 and 6 |

No Rust code changed, so I didn't run clippy or full crate suites.

## Validation gaps

- **CI status not seen:** network access to `api.github.com` was denied, so `required-gate` is unconfirmed.
- **Decisions not checked:** D1126, D1136 and D1137 have no text in the repository. I couldn't confirm the "one approved run" scope.
- **No end-to-end run:** the full toy run needs the BaileyAi host and a paid session.
- **Running gateway not compared:** the pre-flight reads the config file, not what the service loaded. An edit without a restart would go unnoticed.
