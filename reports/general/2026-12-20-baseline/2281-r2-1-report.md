<!-- general/2281-r2 run 1, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 215 s, 405914 tokens, $0.99 -->

# Review: PR #2281, Rusty-Mill/rusty_mill

- **Base:** `c9b373b5de6420ef9c674ed06b41a832ff59aaa7`
- **Reviewed head:** `0e028dfba84fc21be92b2eb85dee6526d0e70aa6` (fetched `pull/2281/head` and confirmed it matches)
- **Verdict: changes required**

## Prior findings at this head

| ID | Status | Evidence |
|---|---|---|
| K1 | **Fixed as reported** | Enqueue now evaluates as `pre_enqueue` and needs no group CI. Reverting the mapping turns tests red. The new stage split has its own defect (finding 1). |
| K2 | **Partly fixed** | Reuse is refused within a snapshot, across restarts and across historical rows. Two paths still miss it (findings 2 and 3). |
| K3 | **Partly fixed** | An untrusted actor or origin now gives `missing_provenance`, and removing either authority check turns tests red. Other unestablished denials still count as policy differences (finding 4). |

## Blocking findings

### 1. P1: Finality can't admit a PR once `main` has moved
**Location:** `integration_replay.py:64`, `:67-70`, `:184`

`Identity.base` stands for two different facts: the base the PR's CI ran against, and the group's actual first parent. `valid()` requires `parents == [base, head]`, while `check_matches` requires the PR check's base to equal that same value.

**Trigger:** `main` advances between PR CI and queueing. CONTRIBUTING tells authors not to update branches for this, because the queue tests against current `main`. In 39 of the last 60 first-parent merges at the base, the merge's first parent was committed after the PR head. That is a proxy for how common this is, not a measurement of CI bases.

**Failure (executed):**
- PR CI and `pre_enqueue` use base `A`, and the group's parents are `[D, head]` with green group CI.
- Finality is refused with `pull_request_required_ci_provenance`. The equivalent historical merge is reported as `missing_provenance`.
- The derived `pre_enqueue_key` (`6fd596cd…`) doesn't match the real intent key (`028f7c80…`), so the documented link is broken.
- Relabelling the PR check with base `D` misstates the evidence. After the honest `pre_enqueue` snapshot, it is refused as `ci_run_identity_reuse`.

**Correction:** Store the reviewed/tested base separately from the group's first parent. Check PR CI and derive `pre_enqueue_key` from the former, and check group CI against the latter. Update the README stage table.

**Regression test:** Pre-enqueue at `A`, then a group on `[D, head]`. It must admit and link to the original intent. Every current positive fixture uses one base for both.

### 2. P1: The supplement report says "eligible" for a row the replay refuses (K2 remainder)
**Location:** `integration_replay_join.py:70`, `:80`

`join_owner_observations` calls `historical()` without `known_runs`, so its per-row decisions skip the cross-row run-ID check that `replay()` applies.

**Failure (executed through the CLI):** Two historical enqueues, PRs 1 and 2, have different heads but both cite run 101. With an owner observation for PR 1, the same output contains:
- `supplement.rows[0].simulated_eligible: true`, with `missing_gates: []`
- `admissions_after: 0`, and the historical row refused with `ci_run_identity_reuse`

This contradicts `supplemental-joins.md`, which says the same evaluator computes eligibility before and after.

**Correction:** Build the historical run map in one shared helper and pass it to both `historical()` calls, or take the report decisions from the replay output. Add a `ci_run_identity_reuse` entry to `gate_names`.

**Regression test:** The scenario above, asserting that the report row matches the historical row.

### 3. P1: Run-ID reuse is accepted when the first use arrives in a late snapshot (K2 remainder)
**Location:** `integration_replay.py:338-341`

An older revision returns `stale_or_duplicate` before its CI runs are compared or stored. The run binding is then lost, although the README says a run ID can't be reused across incompatible bindings.

**Failure (executed):** PR 1 revision 1 cites run 101, PR 1 revision 2 cites run 555, and PR 2 cites run 101 for a different head.

| Delivery order | PR 2 result |
|---|---|
| PR 1 r1, PR 1 r2, PR 2 | refused |
| PR 1 r2, PR 1 r1, PR 2 | **eligible**, and its operation is actionable |

**Correction:** Before the stale return, validate and store attributable run bindings without changing the current snapshot or operations. Define what happens when a late binding contradicts one already admitted.

**Regression test:** Run both orders and assert PR 2 is refused in each.

### 4. P1: Denials that aren't established are still reported as policy differences (K3 remainder)
**Location:** `integration_replay.py:161-166`, `:454-459`

The README says established denials need the same independence and exact scope as approvals. Three cases bypass that, and each returns `expected_policy_difference` instead of `missing_provenance` (executed):
- **Independence unknown:** a review denial with `author: null`, with or without a known controller. `r.actor not in [None, …]` treats an unknown author as independent.
- **Invalid identity:** an authorization denial whose head and base are both `""`, with a matching empty scope.
- **Malformed holds:** `holds` set to `"unknown"`, `{"status": "unknown"}` or `[null]`. Any truthy value counts as an explicit hold.

**Correction:** Require a valid identity for any known denial. Require non-empty author and controller strings in `review_authoritative`. Validate `holds` and `blockers` as null or lists of non-empty strings.

**Regression test:** One case per bullet. The first two should give `missing_provenance`; malformed holds should be rejected at the input boundary.

### 5. P2: No test covers failed checks pinning a run's identity
**Location:** `integration_replay.py:349`, `:411`

The README promises that "Attribution of failed checks also pins run identity." The behaviour works: a failed run 101 followed by reuse on another head is refused. However, changing `green=False` to `green=True` at both call sites leaves all 30 focused tests passing (executed).

**Correction:** Add ledger and historical tests where a failed run is reused on a different head.

## Optional improvements

- `test_offline_entry_has_no_network_or_process_adapter` inspects only `import x` statements in one file. Adding `from urllib import request` leaves it green. Cover `ImportFrom` and the join and report modules.
- No test covers the historical stage-mismatch refusal. Removing it leaves the suite green.
- A `close` row requires a `queued_finality` snapshot, so a PR closed without ever being queued can't supply a valid one.
- Test database connections are left open, which raises `ResourceWarning` on Python 3.14.

## Checks

| Check | Result |
|---|---|
| Focused replay tests | 30 of 30 pass |
| All `.github/scripts` tests, head | 569 run, 1 failure, 1 skipped |
| All `.github/scripts` tests, base | 539 run, with the same failure (`test_tls_fuzz_smoke`, relative log directory), so not from this PR |
| `changes.py check` | Pass, 1480 fragments |
| `SHA256SUMS` | All 22 entries OK |
| Regenerated reports against committed `results/` | Identical |
| Three fixture replays through the CLI | Exit 0 |
| `compileall`, `git diff --check` | Pass |
| New stage tests against the `0cdcbd2a` implementation | All 8 error, mainly showing the schema change rather than isolating each fix |
| Mutation probes | 7 of 10 caught; the misses are finding 5 and the first two optional items |

At the base, the new test modules can't pass because the scripts they import don't exist. Clippy and crate tests don't apply, as no Rust changed.

## Validation gaps

- I didn't see GitHub CI or `required-gate` for this head.
- I didn't read the PR description, review comments or card #1784, because the origin serves only the PR head ref.
- `public-evidence.json` was checked for internal consistency (90 PRs, 379 timeline rows, 59 baseline close events), but not against GitHub.
- The private owner-observation inputs weren't available, so I tested the join only with synthetic data.
