<!-- general/2281-r2 run 3, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 193 s, 381478 tokens, $0.90 -->

# Review: Rusty-Mill/rusty_mill PR #2281

- **Base:** `c9b373b5de6420ef9c674ed06b41a832ff59aaa7`
- **Reviewed head:** `0e028dfba84fc21be92b2eb85dee6526d0e70aa6` (fetched PR head matches)
- **Verdict: changes required**

This tool is offline and guards no live merge, so nothing here is P0.

## Prior findings

| ID | Status at this head |
|---|---|
| K1 | **Fixed as reported.** Enqueue rows are evaluated as `pre_enqueue` and no longer need group CI. A related ordering defect remains (finding 1). |
| K2 | **Partly fixed.** Reuse across event or source head is refused, including after a restart. Reuse of a merge-group run across different PRs and heads is still accepted (finding 2), and the supplement report skips the check (finding 3). |
| K3 | **Partly fixed.** Untrusted actors and disallowed origins now give `missing_provenance`. Denials with unproven independence or malformed holds still count as established (finding 4). |

## Blocking findings

### 1. P1: Finality requires the PR's CI base to equal the group's parent
**Where:** `.github/scripts/integration_replay.py:184`, `:70` and `:118`

**Trigger:** `main` advances between the PR's CI run and the creation of its merge group.

**Failure (executed):**
- I admitted a PR at `pre_enqueue` on base A, then supplied a valid group with parents `[B, head]`. PR CI was still recorded on A, and group CI was green on B.
- Finality was refused with `pull_request_required_ci_provenance`.
- Relabelling the same PR run to base B was refused with `ci_run_identity_reuse`, so truthful evidence has no way through.
- `pre_enqueue_key` is derived from B, so it no longer matches the real enqueue intent. That breaks the README's linking promise.

**Why it matters:** This is the normal case here.
- CONTRIBUTING tells authors not to update branches just to follow `main`.
- `ci_plan.py` notes that the event base "can be older than the merge checkout after main advances".
- In 63 of the 73 first-parent merges in the evidence window, the PR head did not contain the group's parent. By commit timestamps, which are approximate, `main` had moved since the head commit in 48 of 73.

**Correction:** Record the PR's tested/enqueue base separately from the group's actual parent. Check each run against its own base, and link to the enqueue intent explicitly.

**Regression test:** Enqueue on A, then form a group on B with PR CI on A. It must be eligible and linked to the original intent. The current fixtures all use one base.

### 2. P1: One merge-group run and group SHA can admit two different PRs
**Where:** `.github/scripts/integration_replay.py:118`

**Trigger:** Two snapshots claim the same group SHA and `merge_group` run ID, with different PRs and source heads.

**Failure (executed):**
- PR 1 had parents `[A, H1]` and PR 2 had `[A, H2]`. Both used group `ccc…` and run 102, with separate PR runs.
- Both were eligible with no reasons, and two operations were created. The historical path admitted both as well.
- One commit SHA cannot have two parent lists. The run binding leaves out the PR and the group's parents.

**Correction:** Bind merge-group runs to the PR and ordered parents. Also persist an immutable group SHA to parents binding, and apply both to historical rows.

**Regression test:** Run the pair above through the ledger, across a restart, and through historical rows in both orders. The ledger must refuse the second snapshot, and history must refuse both rows.

### 3. P1: The supplement report says "eligible" for rows the replay refuses
**Where:** `.github/scripts/integration_replay_join.py:70` and `:80`

**Trigger:** An owner observation is joined to a historical row whose CI run ID conflicts with another row.

**Failure (executed through the CLI):**
- Both rows in `historical` were refused with `ci_run_identity_reuse`, and `admissions_after` was 0.
- In the same output, the supplement row had `eligible_before: true`, `simulated_eligible: true` and `missing_gates: []`.
- The join calls `historical()` without the known-run map, which contradicts the documented "same evaluator computes eligibility".

**Correction:** Build the run map in one shared helper and pass it to both calls, or take the row decisions from the completed replays.

**Regression test:** Assert that each supplement row matches its `historical` row when run IDs conflict.

### 4. P2: Unestablished denials are still reported as policy differences
**Where:** `.github/scripts/integration_replay.py:454-458` and `:161-166`

**Trigger:** A historical snapshot has an unknown author or malformed holds.

**Failure (executed):** Both cases returned `expected_policy_difference` instead of `missing_provenance` or a rejection:
- A trusted reviewer's denial with `author: null`. The reviewer's independence cannot be shown, yet `supplemental-joins.md` requires it for denials.
- `holds: "unknown"`, because any truthy value counts as a hold. `holds: [null]` behaves the same way.

**Correction:** Require known author and controller values before treating a review as authoritative. Validate holds and blockers as `null` or lists of non-empty strings.

**Regression test:** Both unknown-principal denials and malformed holds or blockers must not produce `expected_policy_difference`.

### 5. P2: Several new guarantees have no test that fails without them
**Where:** `.github/scripts/test_integration_replay_stages.py`

**Failure (executed):** All three replay test files still passed after each of these mutations:
- Removing `base` from the run binding.
- Not binding failed checks, although the README says they pin run identity.
- Ignoring state-evidence provenance when classifying denials.
- Removing the historical stage-mismatch rejection.

**Correction and tests:** Add one negative test for each behaviour.

## Optional improvements
- Add `ci_run_identity_reuse` and `stage_incompatible_ci_event` to the join report's `gate_names`. They currently appear as raw reason codes.

## Checks

| Check | Result |
|---|---|
| Replay tests at head | 30 passed (6 + 16 + 8) |
| Same tests at base | Fail on import, because the module is new |
| New stage tests at `0cdcbd2a` | All 8 error, because the stage fixture did not exist there |
| `changes.py check` | Passed, 1480 fragments |
| `SHA256SUMS`, `compileall`, `git diff --check` | Passed |
| Window report regeneration | Identical to the committed results |
| All `.github/scripts` tests | 569 run, 1 failure, 1 skipped |
| Clippy and crate tests | Not applicable, no Rust changes |

The one failure is in `test_tls_fuzz_smoke.py`, which this PR does not touch. That file also has one failure at the base commit in this sandbox.

## Validation gaps
- **Remote CI:** I did not see the `required-gate` result for this head.
- **Superseded attempts:** After a failed attempt 2, a later snapshot citing a successful attempt 1 of the same run is admitted. The docs do not say whether that should be refused.
- **History versus events:** A run ID that conflicts between the `historical` and `events` sections is accepted in both. The docs do not say whether the check should span them.
- **Source evidence:** I did not re-fetch the public GitHub facts or see the private owner observations. I checked only that the reports reproduce from the committed data.
