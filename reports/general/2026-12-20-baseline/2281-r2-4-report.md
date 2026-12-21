<!-- general/2281-r2 run 4, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 192 s, 423539 tokens, $1.04 -->

# Review: PR #2281, Rusty-Mill/rusty_mill

- **Base:** `c9b373b5de6420ef9c674ed06b41a832ff59aaa7`
- **Reviewed head:** `0e028dfba84fc21be92b2eb85dee6526d0e70aa6`; the fetched PR ref matches it.
- **Verdict: changes required**

The tool is simulation-only, so none of these findings can cause a live merge. They do break the PR's stated contracts and its reported eligibility.

## Prior findings at this head

| ID | Status | Evidence |
|---|---|---|
| K1 | **Fixed as reported** | Enqueue rows are now evaluated as `pre_enqueue`, with no group CI required. Removing the stage branch turns 6 tests red. The new finality stage has a different defect (F1). |
| K2 | **Partly fixed** | Reuse within one snapshot, across a restart and between historical rows is refused. The refusal is still lost in two paths (F2, F3). |
| K3 | **Partly fixed** | Unlisted actors and disallowed origins are now `missing_provenance`. A denial with unproven independence or an invalid identity still counts as established (F4). |

## Blocking findings

### F1 (P1): Finality cannot admit a PR if `main` moved after its PR CI ran
**Location:** `.github/scripts/integration_replay.py:177-187` (`check_matches`), with `:63-70` and `:116-118`

**Trigger:** the queue group's first parent differs from the base PR CI ran against.

`Identity.base` holds two different facts: the base PR CI tested and the group's actual first parent. Finality requires `parents == [base, head]` and also requires the `pull_request` check's `base` to equal that same `base`.

**Failure scenario (executed):** PR CI run 101 passes on base `aaa…`, then the group is built on `999…`.
- **True tested base kept on the PR check:** finality is refused with `pull_request_required_ci_provenance`. A historical merge row gets the same refusal, labelled `missing_provenance`.
- **PR check relabelled to the group parent:** refused with `ci_run_identity_reuse`, because run 101 was bound to `aaa…` at pre-enqueue.
- **Recovery link:** the group's `pre_enqueue_key` no longer equals the real enqueue key.

This is the normal case here:
- ADR-0009 §8 turns "up to date before merging" off and stacks speculative builds on earlier queue entries.
- CONTRIBUTING forbids merging `main` into a PR just to update it.
- In 71 of the last 100 first-parent merges before the base, the first parent's commit time is later than the PR head's. That is a proxy, not proof of each PR's CI base.

The collision fixture uses one base throughout, so it hides the problem.

**Correction:** record the PR's tested/enqueue base separately from the group's first parent. Check PR CI against the former and group CI against the latter. Derive `pre_enqueue_key` from the enqueue base.

**Regression test:** pre-enqueue on base A, then finality with parents `[B, head]`, PR CI on A and group CI on B. Both must be eligible and linked. A PR check with an unrelated base must still be refused.

### F2 (P1): A refused run-ID contradiction is not stored, so the next snapshot is admitted
**Location:** `.github/scripts/integration_replay.py:345-351`

**Trigger:** the first snapshot to mention a run ID contradicts itself.

When `ci_run_identity_reuse` fires, the ledger skips binding every run in that snapshot and records no conflict.

**Failure scenario (executed):**
1. Revision 1 claims one run ID for both the `pull_request` and `merge_group` checks. It is refused.
2. Revision 2 claims that run ID for `pull_request` only, with another ID for the group.
3. Revision 2 is eligible, and its operation has `simulated_actionable: true`.

The historical path marks such a run as contradictory for every affected row. The ledger forgets it, contrary to the README's rule that a run ID cannot be reused across incompatible bindings.

**Correction:** persist contradicted run IDs as conflicted in the same transaction. Still bind the snapshot's other attributable runs.

**Regression test:** the two-revision sequence above, in one process and across a restart. Revision 2 must be refused.

### F3 (P1): The owner-observation report says "eligible" for a row the replay refuses
**Location:** `.github/scripts/integration_replay_join.py:70` and `:80`

**Trigger:** the joined row shares a contradicted run ID with another historical row.

Both `historical(...)` calls omit `known_runs`, so per-row reports skip the cross-row check that `replay()` applies.

**Failure scenario (executed through the CLI):** two scoped enqueue rows reuse run 101 with different heads, and one has an owner observation.
- `supplement.admissions_after` is 0, and both historical rows show `ci_run_identity_reuse`.
- `supplement.rows[0]` shows `simulated_eligible: true` with `missing_gates: []`.

This contradicts `supplemental-joins.md`, which promises the same evaluator and the row's remaining reasons.

**Correction:** build the historical run map in one shared helper and pass it to both calls, or take the report fields from the replay results. Add gate names for the new reasons.

**Regression test:** this two-row CLI case, asserting that each report row matches its `historical` row.

### F4 (P1): Denials without established independence or identity still count as policy differences
**Location:** `.github/scripts/integration_replay.py:161-174` and `:454-459`

**Trigger:** a denial where the author/controller is unknown, or the identity is invalid.

`r.actor not in [s.author, s.controller]` is true when both are `None`. Nothing in `known_denial` checks `identity.valid()`.

**Failure scenarios (executed):** each returns `expected_policy_difference` and should return `missing_provenance`.
- A reviewer denial with `author` and `controller` null and `state_evidence` of unknown origin. The result also lists `unknown_principals` and `state_provenance`.
- An owner authorization denial with `head: ""`, where the evidence scope repeats the same empty head.
- `holds: "unknown"` (a string) also counts as an established hold, because any truthy value does.

`supplemental-joins.md` says established denials need the same independence and exact scope as approvals.

**Correction:** require all of the following before a denial counts:
- a valid identity in the policy repository;
- known author and controller, backed by current state evidence, for review denials;
- well-formed lists for holds and blockers.

**Regression test:** add these three cases to the untrusted-denial test, and keep the trusted-denial control.

### F5 (P2): Two claimed protections have no working test
**Location:** `docs/integration-replay/synthetic-replay.json` (`self_review`, `controller_review`) and `.github/scripts/test_integration_replay_stages.py`

**Failure scenarios (executed by mutation):**
- **Reviewer independence:** I removed the author/controller exclusion from `review_authoritative` and all 30 tests still passed. The policy lists only `reviewer`, so both fixtures fail because the actor is unlisted, not because the review is a self-review.
- **Failed checks pin run identity:** the README promises this. I changed `green=False` to require success, first in the historical scan and then in the ledger. All 30 tests passed each time.

**Correction and regression tests:**
- Add `builder` and `controller` to the reviewers for those two fixtures, so that removing the exclusion turns them red.
- Add ledger and historical cases where a failed run is later reused with a different head.

## Optional improvements

- A failed CI check or mismatched dependency with complete provenance is labelled `missing_provenance`. A separate category would be more accurate.
- Assert the exact reason for each negative fixture, not just that some reason exists.

## Checks performed

| Check | Result |
|---|---|
| Three `test_integration_replay*` modules | Pass, 30 tests (16 + 6 + 8) |
| All `.github/scripts` tests | 569 run, 1 failure, 1 skipped. The failure is in `test_tls_fuzz_smoke` and also fails at the base, so this PR did not cause it. |
| `changes.py check` | Pass, 1480 fragments |
| `SHA256SUMS`, `compileall`, `git diff --check` | Pass |
| Window report regeneration | Identical to the committed `results/` |
| CLI replay of all five committed inputs | Exit 0 |
| Negative fixtures | All 69 refused. Reasons match the fixture names, except the two masked fixtures in F5. |
| New tests at the base | Not run. The modules they import don't exist there, so I used mutations at the head instead. |
| `cargo test` and clippy | Not applicable; no Rust files changed |

## Validation gaps

- I could not see the PR description or GitHub CI, so `required-gate` on this head is unconfirmed.
- I did not re-collect the public GitHub facts in `public-evidence.json`. I only confirmed that the reports derive from them.
- The private owner-decision inputs are unavailable, as the PR itself states.
