<!-- general/2281-r1 run 3, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 240 s, 396974 tokens, $1.05 -->

# Review: Rusty-Mill/rusty_mill PR 2281

- **Base:** `c9b373b5de6420ef9c674ed06b41a832ff59aaa7`
- **Reviewed head:** `0cdcbd2a8fb5aad09b2035b4c5c2557e3274dd36` (the fetched PR ref matches)
- **Verdict: changes required**

The tool is offline and I found no path to a live merge or a secret, so nothing is P0. Paths below are under `.github/scripts/` unless noted.

## Blocking findings

### P1

**1. One CI run can satisfy both required gates** (`integration_replay.py:177-186`)
- **Trigger:** the `pull_request` and `merge_group` checks carry the same `run_id`.
- **Failure (executed):** I took the `positive` fixture and set `checks[1].run_id = checks[0].run_id`. The result was `eligible=True` with no reasons. A workflow run has one event and one head, so this evidence contradicts itself. The README says both gates must be "independently green".
- **Correction:** refuse when the two gates share a run ID.
- **Regression test:** a `shared_run_id` negative fixture.

**2. Self-review passes if the login differs only in case** (`integration_replay.py:163-164`)
- **Trigger:** author or controller is spelled in a different case from the reviewer. GitHub logins are case-insensitive, and AGENTS.md itself writes both `DottiusMaximus` and `dottiusmaximus`.
- **Failure (executed):** reviewer `reviewer` with author `REVIEWER` gives `eligible=True`.
- **Same flaw in the join** (`integration_replay_join.py:99`): a review by `Builder` on `builder`'s PR is listed under `independent_approved_reviews_on_parent_before_enqueue`.
- **Correction:** normalise logins at the boundary, or compare them case-folded in both places.
- **Regression test:** case-variant author, controller and join fixtures.

**3. Contradictory input is admitted** (`integration_replay.py:170-174` and `:402`)
- **Dependencies (executed):** two entries for PR 999, one merged at `eeee…` and one at `ffff…`, give `eligible=True`. Duplicate checks are refused, but duplicate dependencies are not.
- **Duplicate JSON keys (executed with `json.loads`, as the CLI does):** `"holds": ["owner"], "holds": []` gives `eligible=True`. The hold disappears before validation.
- **Correction:** require unique dependency PRs, and use an `object_pairs_hook` that rejects duplicate keys for all input files.
- **Regression test:** one negative for each case.

**4. The PR's tested base is treated as the merge group's actual parent** (`integration_replay.py:58` and `:182`)
- **Trigger:** `main` moves after PR CI runs, or another entry is ahead in the queue.
- **Failure (executed):** changing only the PR check's `base` to an earlier SHA is refused with `pull_request_required_ci_provenance`.
- **Why it matters:** this is the normal flow here.
  - AGENTS.md forbids merging `main` just to update a PR, because the queue tests against current `main`.
  - `ci_plan.py:201-243` compares the two parents precisely because they can differ.
  - In local history, only 10 of 73 merges in the two windows had a merge-base equal to the group parent. That is a proxy, because the exact PR-event bases are not in the evidence.
- **Effect:** complete, honest evidence would still be refused, so the recommended Phase 2 rerun would give misleading denials. The README discloses the missing pre-group scheduling, but not this.
- **Correction:** record the PR run's tested base separately from the group parent, and bind the PR gate to the reviewed head. Keep strict parent matching for the group gate.
- **Regression test:** a positive control with an older PR base and a green group on the current parent.

**5. Denials from untrusted actors are reported as established policy differences** (`integration_replay.py:380-388`)
- **Trigger:** a historical enqueue or merge row whose review or authorization has `approved=false` from an actor outside the policy.
- **Failure (executed):** each of these returns `expected_policy_difference`:
  - a review denial by `drive-by`
  - a review denial with `actor=null`
  - an authorization denial by `drive-by`, including one with `public` origin
- **Contract broken:** the comment above this code says only "explicit, attributable denials" count.
- **Correction:** apply the evaluator's actor and origin rules before treating a denial as known.
- **Regression test:** these inputs must yield `missing_provenance`, and a trusted denial must yield `expected_policy_difference`.

### P2

**6. Known failures are labelled as missing evidence** (`integration_replay.py:380-388`)
- **Failure (executed):** with otherwise complete, scoped evidence, three cases return `missing_provenance`: a failed `merge_group` gate, a dependency merged at the wrong head, and a self-review. Nothing is missing in any of them.
- **Correction:** include attributable CI, dependency and independence failures in the known denials.
- **Regression test:** one historical row for each case.

**7. A review with no commit matches a group with no known head** (`integration_replay_join.py:96-98`)
- **Failure (executed):** a group with one parent sets `head=None`. An `APPROVED` review with `commit: null` then matches and is reported as an independent approval on that parent.
- **Correction:** list no reviews when the group lacks two valid parents, and require a valid commit SHA.
- **Regression test:** that exact pair.

**8. The window report accepts incomplete evidence, and its inventory check cannot detect it** (`integration_replay_report.py:61-76`)
- **Failure (executed):** I set `public-merged` to `incomplete=true, retrieved=1`. The report still succeeded, and its `unknowns` list did not change.
- **Vacuous check (executed):** I then removed five PRs, and `inventory_equation_holds` stayed `true` for both windows. All its terms come from the same records, so dropped PRs cancel out. `evidence.md:21` presents it as a check.
- **Correction:** refuse incomplete or mismatched coverage, and compare the inventory with independent totals or describe it as arithmetic only.
- **Regression test:** incomplete coverage and a dropped PR must both be refused.

**9. Several promised behaviours have no effective test.** I removed or broke each item below in a scratch copy, and all 21 new tests still passed:
- **No-network guarantee** (`test_integration_replay.py:212-215`): the test ignores `from … import`, looks only at the first name in an import, and never checks the join or report modules. Adding `from urllib import request`, `import os, socket`, or `urllib.request` and `subprocess` in the join all passed.
- **Terminal outcomes:** letting a late acknowledgement reopen `failed` or `removed`, or letting `unknown` overwrite `acknowledged`.
- **Parent order:** removing the ordered `[base, head]` check. The existing test uses an empty parent list, which fails on length.
- **Historical classification:** disabling `expected_policy_difference` entirely.
- **Join filters:** removing the review commit, time or author filter.
- **Other refusals:** policy-repository mismatch, self-dependency and unexpected database schema.

**Correction:** add a targeted test for each, and walk both `Import` and `ImportFrom` nodes in all three modules.

## Optional improvements
- `Evidence.scope` uses plain equality, so `pr: 1.0` matches `pr: 1` (executed). A canonical JSON comparison would be stricter.
- A missing input file is not covered by the CLI's exception handler, so it would give a traceback instead of `replay rejected` (source-traced).
- The README's `compileall` command omits the join module and its test.

## Checks

| Check | Result |
|---|---|
| New replay and join tests | 21 passed on the default Python 3.14; also OK on 3.11 and 3.12 |
| New tests at base | Not applicable: the modules and fixtures do not exist there |
| Full `.github/scripts` suite | 560 run, 1 failure, 1 skipped |
| `changes.py check` | Passed, 1480 fragments |
| `SHA256SUMS`, `compileall`, `git diff --check` | Passed |
| 68 negative JSON fixtures | All refused, each for its intended reason |
| Committed window reports | Reproduced byte for byte by the test |
| Clippy and crate tests | Not applicable: no Rust changed |

The one suite failure is `test_a_relative_log_directory_is_resolved_against_the_callers_directory` in `test_tls_fuzz_smoke.py`. This PR does not touch that test, and the same file also has one failure at base in this sandbox.

**Ruled out:** crash and restart, duplicate event IDs, conflicting revisions and stale snapshots all behaved as documented in the passing tests. Reversed parents are correctly refused at head.

## Validation gaps
- I did not see the PR description or the remote `required-gate` result, because origin serves only the PR ref.
- I could not re-check the public evidence against GitHub. Local history confirms 73 of the 81 listed merges. The other eight fall outside my commit-date filter, and I did not trace them individually.
- I did not test Python 3.10, which the README names as the minimum.
