<!-- general/2281-r1 run 4, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 200 s, 389184 tokens, $0.96 -->

**Repository:** Rusty-Mill/rusty_mill, PR #2281
**Base:** `c9b373b5de6420ef9c674ed06b41a832ff59aaa7`
**Head reviewed:** `0cdcbd2a8fb5aad09b2035b4c5c2557e3274dd36` (the fetched PR ref matches)
**Verdict: changes required**

The tool is offline and simulation-only, so none of these defects can merge a PR or leak a secret; nothing is P0. They do break the "fail-closed evaluator" and evidence-classification contracts that the PR exists to establish.

## Blocking findings

### 1. P1: a denial from an untrusted actor counts as an established policy difference
`.github/scripts/integration_replay.py:380-388` (*executed*)

- **Trigger:** a historical enqueue or merge row whose snapshot has `approved: false` from someone outside the policy lists.
- **Cause:** `known_denial` checks that the evidence is current, but never checks who issued it. The comment above it says "only explicit, attributable denials" count.
- **Result:** I started from a snapshot that is otherwise eligible. Each of these returned `expected_policy_difference` instead of `missing_provenance`:
  - review denied by `random-stranger`
  - review denied by the PR author
  - authorization denied by `random-stranger`
  - authorization denied with `actor: null`
  - authorization denied by the trusted actor but with `public` origin, which `evaluate` itself never accepts as authorization
- **Related gap:** a hold on a snapshot with a blank head, base and group is also "established", because the blank scope equals the blank identity.
- **Correction:** apply the same actor, independence and origin rules as `evaluate`, and require `s.identity.valid()`.
- **Regression test:** assert `missing_provenance` for each case above, and `expected_policy_difference` for a trusted denial. No current test covers the second value: replacing the whole expression with `"missing_provenance"` leaves the suite green.

### 2. P1: self-review is admitted when the login differs only in case
`.github/scripts/integration_replay.py:163-164` (*executed through the CLI*)

- **Trigger:** `author: "Reviewer"`, review actor `"reviewer"`, policy reviewer `"reviewer"`.
- **Result:** `eligible: true` with no reasons. GitHub logins are case-insensitive, so this is one person. The controller comparison has the same flaw.
- **Correction:** normalise login case at the input boundary, or compare case-insensitively, for the author, controller, actors and policy lists.
- **Regression test:** `self_review` and `controller_review` fixtures that differ only in case.

### 3. P1: one CI run satisfies both the PR gate and the merge-group gate
`.github/scripts/integration_replay.py:177-187` (*executed through the CLI*)

- **Trigger:** both checks carry `run_id: 5`, one as `pull_request` and the other as `merge_group`.
- **Result:** `eligible: true`. A workflow run has one event and one head SHA, so this evidence contradicts itself. README line 57 requires the two gates to be "independently green".
- **Correction:** refuse when the two checks share a `run_id`.
- **Regression test:** a `shared_run_id` negative fixture.

### 4. P1: a duplicate JSON key silently removes a hold
`.github/scripts/integration_replay.py:402`, also `411-412` (*executed through the CLI*)

- **Trigger:** a snapshot containing `"holds": ["owner hold"], "holds": []`.
- **Result:** exit 0 and `eligible: true`. `json.loads` keeps the last value, so the exact-field check in `record` never sees the conflict. The input hash also covers only the surviving value.
- **Correction:** load all three input files with an `object_pairs_hook` that rejects duplicate keys.
- **Regression test:** a CLI test with duplicate `holds` that expects exit 2.

### 5. P2: the join report lists reviews as "independent" when that is unknown
`.github/scripts/integration_replay_join.py:96-99` (*executed*)

This affects the report field `independent_approved_reviews_on_parent_before_enqueue`, not eligibility.

| Input | Wrong result |
| --- | --- |
| `current_author: null`, review by the actual author `builder` | listed as independent |
| Review with `actor: null` | listed as independent |
| Group with no parents, review with `commit: null` | listed as on the parent, because `None == None` |
| Review at 00:03:20.9, enqueue at 00:03:20 | listed as before the enqueue, because `epoch` drops fractions |

- `group_existed_by_enqueue` (line 107) has the same fraction error.
- **Correction:** require a known head, author and actor, and compare `instant` values as the observation check already does.
- **Regression test:** one case per row. The fixture's `reviews` list is always empty, so removing the author, time, state or commit filter each leaves the suite green.

### 6. P2: the "no network or process adapter" test does not detect one
`.github/scripts/test_integration_replay.py:212-215` (*executed*)

- **Trigger:** I added `from urllib import request` and `from subprocess import run`, and separately `import argparse, socket`. The suite passed both times.
- **Cause:** the test ignores `ImportFrom`, reads only the first name in each import, and parses only the entry script. The join and report modules are never checked.
- **Correction:** check every alias, `ImportFrom`, and all three modules. Prove the checker on a planted import.

### 7. P2: documented behaviours have no guarding test
`.github/scripts/integration_replay.py` (*executed by mutation*)

The code is correct for each of these today, but removing the check leaves the suite green:

- A late acknowledgement cannot reopen `failed` or `removed`. The README states this explicitly.
- A late `unknown` cannot downgrade `acknowledged`.
- The snapshot's repository must match the policy repository.
- A PR cannot depend on itself.
- A historical snapshot must target the same PR as its row.

**Correction:** add one test for each.

## Optional improvements

- `test_every_negative_fixture...` accepts any non-empty reason. I confirmed each fixture currently fails for the reason it names; asserting that reason would keep it so.
- A newer snapshot carrying a hold but a null group is rejected (`ValueError`). The older operation stays `currently_eligible: true` in the database. The failure is loud, but consider letting a hold revoke eligibility without a complete group identity.
- A current, attributable `failure` on the required gate is classed as `missing_provenance`. Document that or reclassify it.
- `owner_immutable_scope_joined` is hardcoded to `False`, even when a fully scoped authorization was preserved and the row is eligible. Rename or compute it.
- The README's `compileall` command omits the join module and its test.

## Checks performed

| Check | Result |
| --- | --- |
| Focused replay and join tests | 21 passed |
| All `.github/scripts` tests | 560 run, 1 failure, 1 skipped |
| `changes.py check` | 1480 fragments ok |
| `SHA256SUMS` from the repository root | all 20 match |
| Committed window reports | reproduced byte for byte by the suite |
| `compileall`, `git diff --check` | clean |
| `ruff check` with its resolved configuration | 40 reports; I did not establish that the repository requires it, so not a finding |
| Mutation probes | 15 run, 12 survived (basis for findings 1 and 5–7) |

- The one failure is `test_tls_fuzz_smoke…test_a_relative_log_directory…`. It also fails at the base SHA in this sandbox, so this PR did not cause it.
- The new tests cannot run at the base because the modules they import do not exist there. I used mutations instead.
- No Rust files changed, so crate tests and clippy do not apply.

## Validation gaps

- I did not see remote CI or `required-gate` for this head.
- I did not see the PR description, so its claims and any self-review statement are unchecked.
- I could not check the public evidence against GitHub. That includes the 90 PRs, the 379 timeline rows and the two #2255 runs. I confirmed only that it is internally consistent.
- The claims about the private ledger's HTTP 403 and Mill Board access cannot be checked from the repository.
