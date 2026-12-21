<!-- general/2281-r1 run 2, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 193 s, 473169 tokens, $1.05 -->

**Verdict: changes required**

- Repository: Rusty-Mill/rusty_mill, PR #2281
- Base: `c9b373b5de6420ef9c674ed06b41a832ff59aaa7` (also the merge base)
- Reviewed head: `0cdcbd2a8fb5aad09b2035b4c5c2557e3274dd36`; the fetched PR ref matches it.

The transactional ledger held up under my probes, and the committed window reports reproduce byte for byte. The defects are in the policy evaluator, the discrepancy classification and the owner-observation join. The tool is simulation-only, so I graded nothing P0.

## Blocking findings

All scenarios were executed at the head in a scratch copy unless marked otherwise.

### P1

**1. Denials from untrusted actors count as established policy differences.** `.github/scripts/integration_replay.py:380-385`
- **Contract:** the comment above it says only "explicit, attributable denials" qualify. `known_denial` never checks the actor against `policy.reviewers` or `policy.authorizers`, and it accepts a `public` origin for authorization denials.
- **Failure:** I took a fully valid enqueue row and changed only the denial. Each of these returned `expected_policy_difference` instead of `missing_provenance`:
  - a review with `approved=false` from `random-stranger`, from the PR author, or from `actor=null`
  - an authorization with `approved=false` from `random-stranger` with `public` origin
- `holds="none"`, a malformed string, is also treated as a known hold.
- **Correction:** apply the same actor, independence and origin rules to denials as to approvals, and require holds and blockers to be lists.
- **Regression test:** each case above yields `missing_provenance`, with a trusted denial as the control. No current test covers this: replacing the whole classification with `"missing_provenance"` leaves all 21 tests green.

**2. PR CI must have been tested on the merge group's base.** `integration_replay.py:177-184`
- **Problem:** `c.base == target.base` applies to both events. For `pull_request`, the tested base is `main` when PR CI ran. `target.base` is the group's first parent at queue time. These are two different facts.
- **Failure:** complete valid evidence whose PR run has an older base is refused with `pull_request_required_ci_provenance` and labelled `missing_provenance`, though nothing is missing.
- **Reach:** the repository tells contributors not to update PR branches just to follow `main`, so this is a normal case. In the last 300 merges before the base, 57 had a first parent committed over an hour after the PR head. That is indicative only, since a later CI rerun could have used the newer base.
- **Correction:** record the PR run's tested base separately, and require equality with the group base only for `merge_group`.
- **Regression test:** an older PR-tested base with a correct group gate is admitted, and a wrong group base is still refused. The `branch_wrong_base` fixture currently locks in the wrong behaviour.

**3. Self-review passes when the login differs only in case.** `integration_replay.py:163-164`
- **Failure:** `author="Reviewer"`, review actor `"reviewer"`, `reviewers=["reviewer"]` gives `eligible=True`. GitHub logins are case-insensitive, so this is the same person.
- **Correction:** normalise principals, or reject non-canonical ones, before the independence and membership checks.
- **Regression test:** case variants of the author and the controller are refused.

**4. A duplicate JSON key can erase a hold.** `integration_replay.py:402`, and the supplement loads at 411-412
- **Failure:** `"holds": ["owner"], "holds": []` exits 0 with `eligible: true`. `json.loads` keeps the last value, so `record()` never sees the duplicate. The README says extra fields are rejected.
- **Correction:** load all three files with an `object_pairs_hook` that rejects duplicate keys.
- **Regression test:** this input exits 2.

**5. The "independent approved reviews" list contains reviews that are not independent or not in force.** `.github/scripts/integration_replay_join.py:96-99`

| Input | Result |
| --- | --- |
| `current_author=null`, approval by the author | listed as independent |
| author `Builder`, reviewer `builder` | listed |
| `actor=null` | listed |
| group with no parents, review with `commit=null` | listed, because `None == None` |
| approval, then `CHANGES_REQUESTED` by the same actor before enqueue | approval still listed |
| review and group at 03:20.900, enqueue at 03:20 | listed as "before enqueue", and `group_existed_by_enqueue=true` |

- The last row comes from `epoch()` truncating to seconds (also line 107). The observation check on line 52 correctly uses `instant()`.
- This list does not feed eligibility, but it is presented as evidence for the review gate.
- **Correction:** require a known author, actor and head, compare normalised logins, use each reviewer's effective state at enqueue, and compare with `instant()`.
- **Regression test:** one case per table row. Removing the author exclusion entirely leaves all tests green today.

### P2

**6. Admission totals count operations that are not admissions.** `integration_replay.py:416-417`
- **Failure:** one `enqueue`, one `remove` and one `create` row, each with a valid snapshot, report `admissions_before=3` and `admissions_after=3`. Only the enqueue is an admission observation.
- `integration_replay_report.py:69` has the same sum. It is masked there because every snapshot is null (source-traced).
- **Correction:** count only `enqueue` and `merge` rows.
- **Regression test:** the mixed input above reports 1.

**7. The collision fixture contradicts the public record it cites.** `docs/integration-replay/collision-replay.json` (`first-entry`), `docs/integration-replay/evidence.md:95-96`
- **Failure:** the fixture gives real run `48163024315` a `merge_group` conclusion of `success`. `evidence.md:88` and `public-evidence.json` record that run as `failure`. `evidence.md` says only the review and permission evidence is synthetic.
- The old operation exists only because of this invented green gate.
- **Correction:** use an invented run ID, or state plainly that the CI conclusion is synthetic and contradicts the real run.
- **Regression test:** any fixture check that reuses a run ID from `collision_runs` must match its conclusion or be declared as an override.

**8. The "late ack cannot reopen a terminal outcome" promise is untested.** `integration_replay.py:319`
- The code is correct. Removing the `{"failed", "removed"}` guard makes `failed` then `acknowledged` end as `acknowledged`, yet all 21 tests stay green.
- **Correction and test:** add `failed→acknowledged` and `removed→acknowledged` cases.

**9. The offline guard test does not detect network imports.** `.github/scripts/test_integration_replay.py:212-215`
- **Failure:** adding `from urllib.request import urlopen` and `from subprocess import run` to the entry point leaves the test green. It inspects only `ast.Import`, only the first name in each statement, and only one of the three modules.
- **Correction:** cover `ImportFrom`, every alias, and the join and report modules.
- **Regression test:** run the checker on source strings containing each import form.

## Optional improvements

- Reject the same dependency PR listed twice with different merged heads; it is currently admitted.
- Use strict types for `version` (`true` is accepted as 1) and for evidence scope (`pr: true` matches PR 1).
- Allow a hold to be recorded while the group is unknown. A revision with `group=null` and a hold exits 2, and the earlier intent stays `simulated_actionable` in that database.
- Close the SQLite connections in tests (Python 3.14 emits a `ResourceWarning`), and add the join files to the README's `compileall` command.

## What held up

- All 68 negative events fail for the gate they name, and the fixture inventory matches its document.
- Crash and restart, duplicate, stale-revision and early-receipt behaviour passed.
- All 12 ordered pairs of receipt outcomes gave the documented state.

## Checks

| Check | Result |
| --- | --- |
| New replay and join tests at head | 21 passed |
| Same tests at base | Import errors, as expected since the modules are new |
| Full `.github/scripts` suite | 560 run, 1 failed, 1 skipped |
| `changes.py check` | Passed, 1480 fragments |
| `SHA256SUMS` | All 20 match |
| Regenerated reports against committed results | Identical |
| Four documented CLI replays, `compileall`, `git diff --check`, `lel_decisions.py check` | Passed |

The one full-suite failure is `test_tls_fuzz_smoke…relative_log_directory…`. That test file also has one failure at the base commit here, so I do not attribute it to this PR.

Clippy and crate tests do not apply, because no Rust changed.

## Validation gaps

- I did not see the PR description, the review state, or the remote `required-gate` result.
- I could not re-check `public-evidence.json` against GitHub; I confirmed only that the reports follow from it.
- The Mill Board and private-ledger statements in the docs are unverified.
