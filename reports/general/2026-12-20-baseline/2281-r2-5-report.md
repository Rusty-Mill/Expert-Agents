<!-- general/2281-r2 run 5, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 225 s, 413600 tokens, $1.05 -->

# Review: Rusty-Mill/rusty_mill PR #2281

- **Base:** `c9b373b5de6420ef9c674ed06b41a832ff59aaa7`
- **Reviewed head:** `0e028dfba84fc21be92b2eb85dee6526d0e70aa6` (the fetched PR ref matches)
- **Verdict: changes required**

K1's original defect is fixed. K2 and K3 are fixed for the cases originally reported, but related cases remain open. All 30 of the PR's tests pass; they don't cover the defects below. The tool is simulation-only and guards no live merge, so nothing is graded P0.

## Prior findings

| ID | Status at this head | Evidence |
|---|---|---|
| K1 | **Fixed** | Enqueue rows are evaluated as `pre_enqueue`, which needs PR CI only. A complete historical enqueue is admitted, and finality still requires group CI. The new stage split has its own defect (finding 1). |
| K2 | **Partly fixed** | Reuse within one snapshot, across a restart and between historical rows is refused. A run ID first seen in a snapshot rejected for reuse is forgotten and can be reused (finding 2). |
| K3 | **Partly fixed** | Untrusted issuers and disallowed origins now give `missing_provenance`. Denials with unknown independence or an invalid identity still count as established (finding 3). |

## Blocking findings

All four behaviour findings were executed against a scratch copy of the head.

### 1. P1: finality can't admit a PR once `main` has advanced since its CI
**Where:** `.github/scripts/integration_replay.py:64`, `:70`, `:184`

**Trigger:** `main` moves between PR CI and group creation. `Identity.base` stands for both the base PR CI tested and the group's actual first parent.

**Scenario:** PR CI ran at base B0 and the pre-enqueue snapshot is admitted. The group's parents are then `[B1, head]`.
- With the PR check recorded truthfully at B0, finality fails with `pull_request_required_ci_provenance`.
- With the check relabelled to B1, it fails with `ci_run_identity_reuse`, because the ledger already pinned that run to B0.
- The group's `pre_enqueue_key` is computed from B1, so it doesn't match the real B0 intent. This breaks the README's promise to link a group to its enqueue intent.

This is a normal sequence here. CONTRIBUTING forbids updating a branch just to catch up, and `ci_plan.py:143` notes that the event base can be older.

**Correction:** Store the PR-tested/enqueue base separately from the group parent base. Check PR CI and derive the intent key from the first, and check group CI and parents against the second.

**Regression test:** Pre-enqueue at B0, then a group on B1 with PR CI at B0. It should be admitted and linked to the original intent. The current fixtures always use one base.

### 2. P1: a rejected snapshot discards its other valid run bindings, so a reused run is admitted (K2 remainder)
**Where:** `.github/scripts/integration_replay.py:347`

**Trigger:** One check in a snapshot conflicts, and binding is then skipped for every check in it.

**Scenario:**
1. Snapshot A binds run 101 and is admitted.
2. Snapshot B reuses 101 and also carries valid group run 202 for group `4…`. It is refused, and 202 is not stored.
3. Snapshot C presents run 202 for a different group, `6…`, and is **admitted**.

In the control, where B doesn't reuse 101, C is refused with `ci_run_identity_reuse`. Similarly, a snapshot that uses run 303 for both events is refused, but the next snapshot can use 303 and be admitted. The README says run IDs can't be reused across incompatible bindings.

**Correction:** Persist every attributable, non-conflicting binding even when the snapshot is refused. Persist a contradictory marker for runs that conflict within one snapshot, as the historical path does with `()`.

**Regression test:** Both sequences above, including one with a restart before the last snapshot.

### 3. P1: unproven denials are still reported as established policy differences (K3 remainder)
**Where:** `.github/scripts/integration_replay.py:165`, `:454-459`

**Trigger:** A historical enqueue or merge row has incomplete principals or identity. Each case below returns `expected_policy_difference` where `missing_provenance` is required:
- **Review denial with `author` and `controller` both null.** `r.actor not in [None, None]` is true, so unknown independence counts as proven.
- **Trusted authorization denial, or `draft: true`, with an empty head and base.** The evidence scope equals the equally empty identity, and `known_denial` never checks `identity.valid()`.
- **`holds: "unknown"`.** Any non-empty string is treated as an explicit hold.

`supplemental-joins.md` promises the same independence and exact scope for denials as for approvals.

**Correction:** Require a valid target identity for any established denial. Require known author and controller in `review_authoritative`. Accept only well-formed lists as holds or blockers.

**Regression test:** Each case above, expecting `missing_provenance`.

### 4. P1: supplemental reports say a row is eligible when the replay refuses it
**Where:** `.github/scripts/integration_replay_join.py:70`, `:80`

**Trigger:** Historical rows contain contradictory CI-run bindings. The join calls `historical()` without the cross-row `known_runs` map.

**Scenario:** Two otherwise valid enqueue rows use run 701 for different heads, and an owner observation is joined to the first. In a single CLI output:
- The supplement row says `eligible_before: true`, `simulated_eligible: true` and `missing_gates: []`.
- The historical row says ineligible with `ci_run_identity_reuse`, and `admissions_after` is 0.

This contradicts the documented per-row remaining reasons.

**Correction:** Build the run map once and share it, or take the report's decisions from the actual before and after replay results.

**Regression test:** Run this input through the CLI and assert that each supplement row matches its historical row.

### 5. P2: several documented behaviours have no guarding test
**Where:** `.github/scripts/test_integration_replay.py`, `.github/scripts/test_integration_replay_stages.py`

I broke 12 behaviours one at a time in the scratch copy. All 30 tests still passed for these six:

| Behaviour broken | Code line | Test needed |
|---|---|---|
| Failed checks also pin run identity | 349 | Failed run, then the same ID on another head |
| State denials require current evidence | 455 | Draft or hold with stale or unknown evidence |
| State denials are ever established | 455 | Trusted draft or hold gives `expected_policy_difference` |
| Historical snapshot stage must match the operation | 443 | Finality snapshot on an enqueue row is refused |
| Pre-enqueue group and parents must be empty | 62 | Pre-enqueue identity with a group is refused |
| A late acknowledgement can't reopen a terminal outcome | 377 | `failed`, then `acknowledged`, stays `failed` |

The code is currently correct on the last row (executed); it only lacks a guard.

## Optional improvements

- A non-object historical row and a run ID above SQLite's 64-bit limit both exit with a traceback (status 1), not the normal `replay rejected` (status 2). Both still refuse.
- `test_offline_entry_has_no_network_or_process_adapter` ignores `from … import …` and doesn't inspect the join module.
- The README's `compileall` command omits the join module and two test files.

## Checks

| Check | Result |
|---|---|
| Focused replay tests | 30 passed |
| Same tests at base | All 3 modules fail to import, as expected because the scripts are new. This doesn't show what each test guards, so I used the mutations above. |
| Negative fixtures, evaluated individually | All 69 refused, each for its intended reason |
| `changes.py check` | Passed, 1480 fragments |
| `SHA256SUMS` | All match |
| Report regeneration | Identical to the committed results |
| `git diff --check` | Clean |
| All `.github/scripts` tests | 569 run, 1 failed, 1 skipped. The failure is in `test_tls_fuzz_smoke.py`; that file on its own also shows one failure at base and head, so it isn't attributed to this PR. |
| Cargo tests and clippy | Not applicable; no Rust files changed |

## Validation gaps

- GitHub access was denied, so I couldn't see the PR description, `required-gate` status or review state.
- I didn't re-verify the public evidence against GitHub. I confirmed only its internal counts (90 PRs, 379 timeline rows) and that the results reproduce.
- I couldn't verify the ownership and status claims for card #1784.

**Verdict: changes required**
