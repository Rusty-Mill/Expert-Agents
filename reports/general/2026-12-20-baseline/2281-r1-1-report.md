<!-- general/2281-r1 run 1, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 182 s, 367028 tokens, $0.99 -->

## Review: Rusty-Mill/rusty_mill PR #2281

- **Base:** `c9b373b5de6420ef9c674ed06b41a832ff59aaa7` (also the merge-base)
- **Reviewed head:** `0cdcbd2a8fb5aad09b2035b4c5c2557e3274dd36` (fetched `pull/2281/head`, which matches)
- **Verdict: changes required**

The tool is offline and simulation-only, so none of this can cause a live merge. The defects matter because the PR's product is a fail-closed evaluator and a trustworthy discrepancy classification. All paths below are under `.github/scripts/`. Every failure below was *executed* against a scratch copy of the head.

## Blocking findings

**1. P1: untrusted or unbound denials are reported as established policy differences** (`integration_replay.py:380-388`)
- `known_denial` checks only that the evidence is current. It never checks the actor against `policy.reviewers` or `policy.authorizers`, the authorization origin, or `identity.valid()`.
- The comment above it says only "explicit, attributable denials" count and mis-scoped evidence does not.
- **Trigger:** a historical `enqueue` row with otherwise valid evidence, changed in one of these ways:
  - `review.approved=false` with actor `random-stranger`, `null`, or the PR author
  - `authorization.approved=false` from `random-stranger`, or with origin `public`
  - an empty identity (`head`, `base` and `group` are `""`, `parents` is `[]`) with matching scope and `draft=true`
  - `holds="none"` (a malformed string)
- **Result:** each returns `expected_policy_difference` instead of `missing_provenance`.
- **Correction:** require a valid identity, a configured actor, a non-public origin for authorization, and well-typed holds and blockers.
- **Regression test:** each row above expects `missing_provenance`, and a trusted denial expects `expected_policy_difference`. No test covers this today: forcing `known_denial` to false leaves all 21 tests green.

**2. P1: one CI run can satisfy both required gates** (`integration_replay.py:177-186`)
- The two events are validated separately, and their run IDs are never compared. A workflow run has only one event, so a shared ID is contradictory evidence. The README requires both gates to be "independently green".
- **Trigger:** the positive fixture with the `merge_group` check's `run_id` set to the `pull_request` check's `run_id`.
- **Result:** `eligible: true`, no reasons.
- **Correction:** refuse when the two run IDs are equal.
- **Regression test:** add a `shared_run_id` negative fixture.

**3. P1: the self-review check is bypassed by login casing** (`integration_replay.py:163-164`)
- GitHub logins are case-insensitive, but the comparison is exact. This repository's own AGENTS.md writes one account as both `DottiusMaximus` and `dottiusmaximus`.
- **Trigger:** author `Reviewer`, review actor `reviewer`, configured reviewer `reviewer`.
- **Result:** `eligible: true`. The same comparison covers the controller.
- **Correction:** compare normalized logins, and reject principals with surrounding whitespace (author `"reviewer "` is also admitted).
- **Regression test:** case-variant author and controller fixtures must be ineligible.

**4. P1: contradictory dependency evidence is admitted** (`integration_replay.py:170-175`)
- Duplicate checks are refused, but duplicate dependencies are not.
- **Trigger:** two entries for PR 9, one required and merged at `eee…`, the other at `fff…`.
- **Result:** `eligible: true`, though one PR cannot have merged at two heads.
- **Correction:** require unique dependency PR numbers.
- **Regression test:** a duplicate or conflicting dependency fixture.

**5. P2: the join lists reviews as "independent approved" when they are not** (`integration_replay_join.py:96-99`)
- The field `independent_approved_reviews_on_parent_before_enqueue` included each of these:
  - a review with `commit: null` when the group has one parent (`head` becomes `None`, so `None == None`)
  - the builder's own review when `current_author` is `null`
  - the author's review under different casing
  - a review with a `null` actor
  - an approval followed by `CHANGES_REQUESTED` from the same actor before enqueue
- This affects the report only, not eligibility.
- **Correction:** return nothing when the head, author or actor is unknown, normalize logins, and use each reviewer's latest effective state.
- **Regression test:** one case per bullet. Every test uses `reviews=[]`, so removing the author, state or time filter leaves the suite green.

**6. P2: the join overwrites scoped authorization evidence** (`integration_replay_join.py:74-78`)
- The comment says the observation "must not overwrite that evidence", and the docs say existing scoped authorization is preserved.
- **Trigger:** an existing authorization from `owner`, fully scoped and current, with `approved: null` (an explicit unknown).
- **Result:** it becomes `unbound_owner_observation`, `approved: true`, with partial scope. The original actor, source and scope are lost. The row still cannot admit, because the new evidence is expired.
- **Correction:** write the observation only when the existing evidence is the `unknown`/`missing` placeholder, or keep it in a separate field.
- **Regression test:** scoped `approved: null` evidence survives the join unchanged.

**7. P2: a non-replay database can be accepted** (`integration_replay.py:225-228`)
- The README says "A non-replay database is refused", but only tables are inspected.
- **Trigger:** `--db` names a SQLite file containing only a view.
- **Result:** exit 0, and the replay tables are written into it.
- **Correction:** inspect every `sqlite_master` object, not just tables.
- **Regression test:** a view-only database exits 2 and stays unmodified.

**8. P2: the "no network" test does not test that** (`test_integration_replay.py:212-215`)
- It ignores `from … import`, reads only the first name of each `import`, and scans only the entry file.
- **Trigger:** I added `from urllib.request import urlopen` and `import math, socket` to the entry file, and `import socket, urllib.request` to the join module.
- **Result:** the test still passes.
- **Correction:** walk `Import` and `ImportFrom`, check every alias, and scan all three modules.
- **Regression test:** run the checker on source strings containing each of those import forms.

**9. P2: documented refusals have no guarding test**
- Removing each of these leaves all 21 tests green:
  - the rule that failed or removed outcomes are terminal (`integration_replay.py:319`; the README says a late ack cannot reopen them)
  - the distinct head/base/group check (`:59`)
  - the self-dependency check (`:171`)
- **Correction:** add a `failed` then `acknowledged` sequence that stays `failed`, plus a fixture for each identity and dependency refusal.

## Optional improvements

- Reject duplicate JSON keys. `"holds": ["owner hold"], "holds": []` is currently admitted because the last key wins.
- Tighten numeric types: `version: true`, `version: 1.0` and a scope `pr: true` are all accepted as 1.
- Catch `OverflowError`. A revision of 2^70 fails closed, but with a traceback and exit 1 instead of `replay rejected`.
- Add `integration_replay_join.py` and its test to the README's `compileall` command.

## Checks performed

| Check | Result |
|---|---|
| Focused replay and join tests | 21 passed |
| Full `.github/scripts` suite | 560 run, 1 failure, 1 skipped |
| The failing `test_tls_fuzz_smoke` module, at base | Also 1 failure; its test and script are unchanged by this PR |
| `changes.py check` | Passed, 1480 fragments |
| `sha256sum -c SHA256SUMS` | All match |
| `git diff --check` | Clean |
| Window reports regenerated from public evidence | Byte-identical to the committed files (via the test) |
| Negative fixtures | All 68 refused, each for the intended reason |
| `negative-fixtures.md` against the JSON | Matches; `wrong_parents` is documented as separate |
| Lifecycle counts in `evidence.md` | Match the committed data, including 59 `closed` events for 58 merges |

These promises held: atomic crash and restart, conflicting event IDs and revisions, stale snapshots, early receipts, the #2255 collision, and no carry-over of an owner observation to a later enqueue.

The new tests cannot pass at base because the modules they import do not exist there. That is source-traced; I did not run them at base. No Rust files changed, so clippy and crate tests do not apply.

## Validation gaps

- I did not see GitHub's `required-gate` or CI state for this head, or the PR description.
- I could not check `public-evidence.json` against GitHub, only its internal consistency.
- After a lost acknowledgement for one group, a new group for the same PR becomes `simulated_actionable` while the old intent is still `unknown` (executed). The README defines reconciliation per identity and does not say whether an unresolved older intent should block a new one. The owner should settle this before any Phase 2.
