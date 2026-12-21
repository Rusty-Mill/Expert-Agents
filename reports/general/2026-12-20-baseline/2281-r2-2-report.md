<!-- general/2281-r2 run 2, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 259 s, 417619 tokens, $1.13 -->

# Review: Rusty-Mill/rusty_mill PR 2281

- **Base:** `c9b373b5de6420ef9c674ed06b41a832ff59aaa7`
- **Head reviewed:** `0e028dfba84fc21be92b2eb85dee6526d0e70aa6` (the fetched PR ref matches)
- **Verdict: changes required**

The tool is offline and simulation-only, so nothing here can merge or leak anything today. The three P1s are broken contracts in its output.

## Prior findings at this head

| ID | Status | Evidence |
|---|---|---|
| K1 | **Original defect fixed, related stage defect remains** | A pre-enqueue snapshot with no group is now admitted on PR CI alone. Finality still can't handle a base that moved after PR CI (finding 1). |
| K2 | **Fixed in the evaluator, ledger and historical replay; not in the join report** | Reuse is refused within a snapshot, after a restart, and in either historical row order. The owner-observation report skips the check (finding 2). |
| K3 | **Partly fixed** | Untrusted issuers and disallowed origins no longer establish a denial. Denials with unknown principals or an unknown identity still do (finding 3). |

## Blocking findings

### 1. P1: Finality treats the PR's tested base and the group's actual parent as one value
`.github/scripts/integration_replay.py:64`, `:70`, `:118`, `:184`

**Trigger:** `main` advances, or another queue entry lands, between PR CI and group creation.

`parents` must equal `[base, head]`, and the PR check must also have `c.base == target.base`. One `base` therefore has to be both the base PR CI tested and the group's first parent.

**Failure (executed):** I admitted a pre-enqueue snapshot at base `aaaa…`. I then supplied a group with parents `[ffff…, head]` and green group CI.
- **PR check keeps its true base:** refused with `pull_request_required_ci_provenance`.
- **PR check rewritten to the new base:** refused with `ci_run_identity_reuse`, because the run is already bound to the old base.
- **Recovery link:** the group's `pre_enqueue_key` no longer matches the real pre-enqueue operation.
- **Historical merge row:** complete evidence is reported as `missing_provenance`. The same row with an unchanged base is admitted.

This is normal operation here:
- CONTRIBUTING forbids updating a branch just to bring it up to date, because the queue tests against current `main`.
- `ci_plan.py:143` notes that the event base can be older after `main` advances.
- In the PR's own two-day window, 63 of 73 first-parent merges landed on a parent that was not in the PR head's history. That is a proxy, since the exact PR CI bases are not in the repository.

**Correction:** Record the source/tested base separately from the group's first parent. Check PR CI and derive `pre_enqueue_key` against the former, and check group CI against the latter. Update the README stage table.

**Regression test:** Pre-enqueue at base B1, then a group with parents `[B2, head]`. It must be admitted, link to the B1 intent, and still refuse a group check on the wrong parent.

### 2. P1: The owner-observation report says "eligible, no missing gates" for rows the replay refuses
`.github/scripts/integration_replay_join.py:70`, `:80`

**Trigger:** Two historical rows with contradictory bindings for one run ID, one of them with an owner observation.

Both `historical(...)` calls omit `known_runs`, so run-ID contradictions across rows are never seen.

**Failure (executed through the CLI):** PRs 1 and 2 both claim the same run ID with different heads.
- The replay refuses both with `ci_run_identity_reuse`, and `admissions_after` is 0.
- In the same output, the supplement row for PR 1 says `simulated_eligible: true` and `missing_gates: []`.

This contradicts `supplemental-joins.md`, which says the same evaluator computes eligibility before and after.

**Correction:** Build the historical run bindings in one shared helper and pass them to both calls, or take the per-row results from the replay output. Add a `gate_names` entry for `ci_run_identity_reuse`.

**Regression test:** Run that two-row document through the CLI and assert that each report row matches its historical row.

### 3. P1: A denial with unknown principals or an unknown identity still counts as an established policy difference (K3 remainder)
`.github/scripts/integration_replay.py:165`, `:454-459`

**Trigger:** A historical row carrying a denial while author/controller, or head/base, is unknown.

`r.actor not in [s.author, s.controller]` is true when both are `None`, so unknown independence passes. `known_denial` also never checks `s.identity.valid()`, so evidence scoped to an empty head and base counts as exactly scoped.

**Failure (executed):** Each of these returned `expected_policy_difference` instead of `missing_provenance`:
- A review denial with author and controller both `null`, or both `""`.
- An authorization denial with head and base both `""`.
- `draft: true` with head and base both `""`.

As a control, a denial by a reviewer who is the known author correctly returns `missing_provenance`. The docs require denials to meet the same independence and exact-scope checks as approvals. The code comment at line 452 says mis-scoped evidence is not an established violation.

**Correction:** Require known, non-empty author and controller in `review_authoritative`, and require a valid identity before any denial is authoritative.

**Regression test:** Add those cases to `test_untrusted_denial_is_missing_provenance_same_authority_rules`.

### 4. P2: The self-review and controller-review fixtures don't test independence
`docs/integration-replay/synthetic-replay.json` (`self_review`, `controller_review`), listed in `negative-fixtures.md`

**Trigger:** Any regression in the independence rule.

The fixtures use actors `builder` and `controller`, but the policy's only reviewer is `reviewer`. They are refused as untrusted, the same as `review_untrusted`.

**Failure (executed):** I deleted `and r.actor not in [s.author, s.controller]` and all 30 tests still passed. The code itself is correct: a trusted reviewer who is also the author or controller is refused.

**Correction and test:** Set `author` or `controller` to `reviewer` in those fixtures, so that deleting the rule turns the suite red. Regenerate the hashes.

### 5. P2: Several documented refusals have no test
`.github/scripts/integration_replay.py:347`, `:349`, `:393`, `:411`, `:443`, `:445`

**Trigger:** A regression in any of these guards. I removed each one separately and all 30 tests stayed green (executed):
- Failed checks also pin run identity, in both the ledger and the history scan.
- A snapshot refused for run-ID reuse does not store its other run bindings.
- Input with the wrong schema version is refused.
- Historical rows with the wrong stage or the wrong target are refused.

**Correction and test:** Add one negative test per guard. For example, bind a run through a failed check, then reuse its ID with another head and expect `ci_run_identity_reuse`.

## Optional improvements

- **Attempt order:** Attempt 2 failing in revision 1, then attempt 1 succeeding in revision 2, is admitted (executed). No document promises attempt ordering, but refusing an older attempt would be safer.
- **Malformed input:** A `null` historical row, or a run ID above 64 bits, exits 1 with a traceback instead of the usual `replay rejected` exit 2. Both still refuse.

## Checks performed

| Check | Result |
|---|---|
| Focused replay tests at head | 30 passed |
| New tests at base | All 3 modules error, because the implementation doesn't exist there |
| Stage tests against the 0cdcbd2a scripts | All 8 error. The head fixtures use a new schema, so this doesn't show that each test isolates its defect |
| `changes.py check` | Passed, 1480 fragments |
| `SHA256SUMS`, `compileall`, `git diff --check` | Passed |
| Window reports regenerated | Identical to the committed results |
| Negative fixture audit | All 69 refused; only the two in finding 4 miss the condition they name |
| All `.github/scripts` tests | 569 run, 1 failure in `test_tls_fuzz_smoke`. This PR doesn't touch that module, which also has 1 failure at base |

Clippy and crate tests don't apply because no Rust changed.

## Validation gaps

- I did not see the remote `required-gate` result for this head.
- I did not see the PR description or the review comment that `evidence.md` cites, so I checked none of their claims.
- The public GitHub facts were checked only for internal consistency and reproducibility, not against GitHub.
