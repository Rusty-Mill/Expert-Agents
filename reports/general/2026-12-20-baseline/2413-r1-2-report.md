<!-- general/2413-r1 run 2, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 178 s, 491373 tokens, $1.03 -->

I've finished probing the head in a scratch copy, and this is the review.

# Review: Rusty-Mill/rusty_mill PR #2413

- **Base SHA:** `3e7ebcbc4dbcde9382d745f93d8c1e70ad37a5c2`
- **Reviewed head SHA:** `3dd9812a33a27d2bb12efcaeddc0564baf03c2b3` (matches the fetched `pull/2413/head`)
- **Scope:** the base is not an ancestor of the head; their merge-base is `4841b69f`. The Wheelhouse and Mill Board "removals" in the literal base-to-head diff are #2400, which landed on `main` later. This PR doesn't revert them, and `git merge-tree` against the base is clean. I reviewed the PR's own 13 files, `4841b69f..3dd9812a`.

## Blocking findings

### 1. P1: `required_job_keys` silently drops required jobs when it meets syntax it doesn't know
**Location:** `.github/scripts/ci_plan.py:241`

The docstring (line 238) promises "Unknown gate syntax fails closed". The regex instead accepts the longest leading run of plain `- key` lines and ignores whatever follows.

**Trigger:** a comment, blank line, quoted key or trailing comment in the gate's `needs`, or no newline at the end of the file. Today's `ci.yml` has none of these and parses correctly to 41 keys.

**Failure scenario (executed)**, using the real `ci.yml` with one edit each:

| Edit to `needs` | Keys returned (of 41) |
|---|---|
| Comment line after `plan-tests` | 2 |
| `- test # x` | 15 |
| `- "test"` | 15 |
| Blank line before `test` | 15 |

A two-item list with no final newline returned only the first item.

I also ran this through `GitHubReads.required_ci` with a comment added before `test`:
- The fixture manifest and its verifier both used the 15-key list. The run was accepted with `jobs_complete=True`, and `test` was not covered.
- With all 41 provider jobs present and honestly labelled, the join refused. With the dropped jobs relabelled to a surviving key, it accepted.

Nothing live calls this helper yet, but the P2 README names it as the source of required coverage.

**Required correction:** consume the whole `needs` block and refuse any line that isn't a recognised entry. Also refuse a duplicate `needs` or `required-gate`.

**Regression test:** each edit above must raise `required_job_keys_unavailable` or return all the keys. The current test only tries `required-gate: {}`, which has no gate block at all.

### 2. P2: a corrupt ZIP member crashes the observer instead of being reported as unavailable
**Location:** `.github/scripts/integration_checkout.py:62`; also escapes `integration_readers.py:463` and `integration_services.py:111`

The new `archive_record` is meant to turn bad archives into `checkout_archive_invalid`. It doesn't catch `zlib.error`, which is not a `ValueError`, `RuntimeError` or `BadZipFile`.

**Trigger:** an archive with a valid directory but a damaged deflate stream, whose bytes match the provider digest.

**Failure scenario (executed):** `archive_record`, `required_ci` and the one-shot service entry all raised a raw `zlib.error`. The service recorded no "unknown" observation, and no database was created. It does not produce a false pass.

The merge-base crashes the same way, so this is not a regression. It is still a defect in the new function that now owns this check.

**Required correction:** convert decompression errors (`zlib.error`, `EOFError`, `lzma.LZMAError`) to `checkout_archive_invalid`.

**Regression test:** corrupt a deflated member, update the digest, and expect `Unavailable` plus a recorded gap.

### 3. P2: several new refusals have no test
**Location:** `.github/scripts/test_integration_checkout.py`

I disabled each check below in the scratch copy. Both `test_integration_checkout` and `test_integration_services` stayed green each time (executed).

| Check | Location |
|---|---|
| Latest run must be completed and successful | `integration_readers.py:428` |
| Required work must not finish after the gate | `integration_readers.py:461` |
| An `executed` receipt needs a successful provider job | `integration_checkout.py:167` |
| All executed jobs must share an identical checkout | `integration_checkout.py:178` |
| `tested_checkout` refuses history without exactly two parents | `ci_plan.py:229` |
| Duplicate gate keys are refused | `ci_plan.py:246` |

The P2 README states the success, identical-checkout and two-parent rules as part of the contract.

**Failure scenario:** any of these can be removed, and a failed job or mismatched checkout loses its guard without CI noticing.

**Required correction and regression tests:** add one negative case per row, asserting the specific error code. For the identical-checkout case, change only one job's `commit`; a changed tree or parent is caught by another check.

## Optional improvements

- **Failed CI now reads as "unknown".** At the merge-base, a failed latest run returned a row with `conclusion: failure`. The head raises `latest_run_not_successful` and returns no CI row. Both block, but the README could say so.
- **Generic assertions.** The mutation table in `test_producer_context_checkout_coverage_and_reuse_negatives` accepts any `Unavailable`. Asserting the code would show that each case fails for its named reason.
- **Key-to-job binding.** `verify_record` doesn't check that a receipt's `key` belongs to its job `name`. The docs assign that to the verifier, so a future live verifier must enforce it.

## Checks performed

| Check | Result |
|---|---|
| `test_integration*.py` | 125 passed |
| `test_ci*.py` | 113 passed |
| `python3 .github/scripts/changes.py check` | 1593 fragments ok |
| `docs/integration-observe/SHA256SUMS`, from the repo root | All match |
| `reproduce_services.py` against `service-results.json` | Identical |
| `p2/producer.json` against the fixture's manifest | Identical |
| 16 single-check mutations | 6 caught, 10 survived |

Of the 10 survivors, six are finding 3. The tree and parent checks are backed up by the later commit comparison. The other two are the artifact-ID and combined-size guards, plus the provider head/status condition is a third minor one; I don't treat these as blocking.

- **At the merge-base:** the new test file can't run there because it imports a module this PR adds, so I relied on mutations instead.
- **Clippy and crate tests:** not applicable, since the PR's own diff has no Rust files.

**Axes with no finding:**
- **Authority:** the default verifier refuses, and replayed or wrongly bound capabilities are refused.
- **Stage and ordering:** prior-attempt archives and runs that advance mid-read are refused.
- **Persistence:** the PR adds no stored state.

## Validation gaps

- **PR description and hosted CI:** network access to `api.github.com` was denied, so I saw neither. `required-gate` on this head is unconfirmed.
- **Re-run artifacts:** the "full retry" test replaces the first attempt's artifact. If GitHub lists `tested-tree` from both attempts, the reader refuses every re-run as ambiguous. That is safe, but the retry path would never succeed. I couldn't check the provider's behaviour.
- **Live producer and verifier:** neither exists yet, as the PR says, so authentication was only exercised with synthetic fixtures.

## Verdict: **changes required**
