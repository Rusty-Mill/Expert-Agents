<!-- general/2281-r1 run 5, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 220 s, 322652 tokens, $1.03 -->

# Review: Rusty-Mill/rusty_mill PR 2281

- **Base:** `c9b373b5de6420ef9c674ed06b41a832ff59aaa7`
- **Head reviewed:** `0cdcbd2a8fb5aad09b2035b4c5c2557e3274dd36`. The fetched PR ref matches it.
- **Verdict: changes required**

The tool is offline and guards no real merge, so nothing is P0. Paths below are under `.github/scripts/` unless stated.

## Blocking findings

### 1. P1: Denials from untrusted actors count as established policy differences
`integration_replay.py:380-385`

- **Problem:** `known_denial` checks that the evidence is current and `approved is False`. It never checks that the actor is in `policy.reviewers` or `policy.authorizers`, or that an authorization denial is non-public. The comment above it says "only explicit, attributable denials" count, which is false.
- **Failure (executed):** I took a fully eligible historical merge row and changed one attestation at a time. Each of these returned `expected_policy_difference` instead of `missing_provenance`:
  - review denied by `random-stranger`
  - review denied by `actor: null`
  - authorization denied by `random-stranger`, with either `owner_supplied` or `public` origin
- **Two more routes to the same result (executed):**
  - An identity with empty head, base and group matches an equally empty evidence scope, so a draft flag counts as established.
  - A malformed `holds: "none"` counts as a hold.
- **Correction:** Require a valid identity, a trusted actor and an allowed origin before counting a denial. Require well-formed lists for holds and blockers.
- **Regression test:** Each case above must give `missing_provenance`, and a trusted denial must give `expected_policy_difference`. No current test covers this classification.

### 2. P1: The PR's tested base is treated as the merge group's parent
`integration_replay.py:177-184`, also `:75-80`

- **Problem:** `pull_request` CI must have `base == target.base`, but `target.base` is the group's first parent. These are different facts whenever `main` moves or another entry is queued ahead. ADR-0009 lines 192-194 describe that case.
- **Failure (executed):** An otherwise eligible snapshot whose PR check truthfully records another base is refused with `pull_request_required_ci_provenance`, and reported as `missing_provenance`. The only way to pass is to record a base that CI did not test.
- **How common (executed on git history):** In 39 of the last 60 first-parent merges, the PR head commit is older than the base parent it merged onto. For example, #2277's head is from 17:14:15Z and its base parent from 17:34:34Z. This is commit-time evidence, not run records.
- **Same cause in the evidence scope (source-traced):** `Evidence.current` requires every scope to equal the full identity, including the group SHA. A review made before enqueue cannot know that SHA. The README's note about pre-group scheduling does not cover this.
- **Correction:** Model the PR-tested base separately from the group parent. Scope review and PR-CI evidence to facts that exist at that stage, and keep the strict group and parent binding for `merge_group`.
- **Regression test:** PR CI green on base X plus group CI green on parent Y is eligible. Wrong group parents stay refused.

### 3. P1: The owner join ignores a contradictory enqueue head
`integration_replay_join.py:62-80, 109`

- **Problem:** The public event's `head_sha` is copied into the report but never compared with the snapshot's `identity.head`.
- **Failure (executed):** With event `head_sha` `9999…` and snapshot head `bbbb…`, the row reports `simulated_eligible: true` and `missing_gates: []`.
- **Correction:** Reject the join when a non-null event head differs from the snapshot head. A null head stays unknown.
- **Regression test:** That mismatch must raise `ValueError`.

### 4. P1: Self-review passes when login case differs
`integration_replay.py:163-164`, `integration_replay_join.py:99`

- **Problem:** Independence uses case-sensitive comparison, but GitHub logins are case-insensitive. `AGENTS.md` itself writes both `DottiusMaximus` and `dottiusmaximus`.
- **Failure (executed):** Author `builder`, reviewer and policy entry `BUILDER` gives `eligible=True` with no reasons.
- **Correction:** Normalise login case before every principal comparison.
- **Regression test:** Case variants of the author and the controller must be refused as reviewers.

### 5. P1: Duplicate JSON keys can erase a hold
`integration_replay.py:402, 411-412`

- **Problem:** Plain `json.loads` keeps the last duplicate key before `record()` checks the fields. The README says extra fields are rejected.
- **Failure (executed through the CLI):** `"holds": ["owner hold"], "holds": []` was accepted, and the operation came out `currently_eligible: true`.
- **Correction:** Use an `object_pairs_hook` that rejects duplicates for all three input files.
- **Regression test:** That input must exit 2.

### 6. P2: Unknown facts are listed as independent approvals
`integration_replay_join.py:96-99`

- **Problem:** The output field `independent_approved_reviews_on_parent_before_enqueue` fails open on unknown values. It does not change eligibility.
- **Failures (executed):**
  - `current_author: null` lists every approval as independent.
  - Group `parents: []` plus review `commit: null` matches, because `None == None`.
  - An approval followed by the same actor's `CHANGES_REQUESTED` before enqueue is still listed. `supplemental-joins.md:67` calls for effective state.
- **Correction:** Require a known author, exactly two valid parents and a valid commit SHA. Resolve each reviewer's latest effective state.
- **Regression test:** All three inputs must give an empty list.

### 7. P2: Several promised behaviours have no working test
`test_integration_replay.py`, `test_integration_replay_join.py`

I broke each behaviour below in a scratch copy, and all 21 tests stayed green:

| Behaviour removed or broken | Location |
|---|---|
| No-network rule: added `from urllib import request` and `from subprocess import run` | `integration_replay.py` |
| No-network rule: added `import socket, urllib.request` | `integration_replay_join.py` |
| Late ack cannot reopen a `failed` or `removed` outcome | `integration_replay.py:319` |
| Ordered `[base, head]` parents (only `[]` is tested) | `:58` |
| Policy repository match | `:150` |
| Self-dependency refusal | `:171` |
| Discrepancy classification, forced either way | `:388` |
| Join review filters: author, state and commit | `integration_replay_join.py:97-99` |

- **Cause of the network gap:** The test at line 212 reads only `ast.Import`, only its first name, and only the entry file.
- **Late ack:** The current code handles this correctly. Only the test is missing.
- **Correction:** Add a focused test for each row. The import test should cover `ImportFrom`, every alias and all three modules.

## Optional improvements

- A new group becomes `simulated_actionable` while an older group for the same PR is still `unknown` (executed). This matches the documented formula, but settle it before any live phase.
- `version: true` is accepted as 1, and a scope with `pr: true` matches PR 1. Strict type checks would close both.
- `provenance_complete_admission_observations` and `policy_replay_complete` are hardcoded in the report script. Derive them or label them as constants.
- The README's `compileall` command omits the join module and its test.

## Checks

| Check | Result |
|---|---|
| Two new test modules at head | 21 passed |
| Same tests at base | Fail on import because the module is absent, so this says little about individual tests |
| Full `.github/scripts` suite | 560 run, **1 failed**, 1 skipped |
| `changes.py check` | Passed, 1480 fragments |
| `SHA256SUMS` from the repo root | All 20 OK |
| Regenerated window reports | Identical to the committed results |
| Negative fixtures | All 68 refused, each for its intended reason |
| `compileall` on the replay scripts, `git diff --check` | Passed |

The one failure is `test_tls_fuzz_smoke…test_a_relative_log_directory_is_resolved_against_the_callers_directory`. It also fails at base here, so this PR did not introduce it.

## Validation gaps

- I did not see the PR description, GitHub CI or `required-gate` status. The origin serves only the head ref.
- I could not check `public-evidence.json` against GitHub. I only confirmed that the reports reproduce from it.
- I did not run clippy or cargo tests, as no Rust files changed.
