<!-- general/2413-r1 run 4, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 1116 s, 494826 tokens, $1.15 -->

# Review: Rusty-Mill/rusty_mill PR #2413

- **Base:** `3e7ebcbc4dbcde9382d745f93d8c1e70ad37a5c2`
- **Reviewed head:** `3dd9812a33a27d2bb12efcaeddc0564baf03c2b3` (the fetched PR ref matches)
- **Diff scope:** the base is ahead of the merge base (`4841b69f`). The `rusty_mill_board`, `wheelhouse`, `WRITE-ACTIONS.md` and two change-fragment "deletions" in the two-dot diff are #2400, which this branch lacks. They are not reverts. A trial merge is clean and contains only this PR's 13 files.

## Verdict: **changes required**

The core join held up. It refused the wrong producer, context, tree, parents, attempt and coverage, as well as unverified producers. It is inert: no workflow or live verifier uses it.

## Blocking findings

### 1. P1: `required_job_keys` silently truncates the gate's dependency list
**Location:** `.github/scripts/ci_plan.py:241`

The docstring says "Unknown gate syntax fails closed". The regex instead takes the longest run of plain `      - key` lines and ignores whatever follows.

**Trigger:** any annotated, quoted or separated item in `needs`. Today's `ci.yml` parses correctly, with 41 keys matching all 41 non-gate jobs.

**Failure scenario (executed):** each input below should return the full list or refuse.

| Gate `needs` content | Result |
|---|---|
| `- fmt`, `- test # windows`, `- build` | `['fmt']` |
| `- fmt`, a comment line, `- test` | `['fmt']` |
| `- fmt`, `- 'test'` | `['fmt']` |
| `- fmt`, blank line, `- test` | `['fmt']` |
| `- fmt`, `- test` with no final newline | `['fmt']` |
| two `needs:` keys, or two `required-gate:` jobs | first one only |
| `required-gate:` under `on:`, before `jobs:` | keys from the wrong mapping |

Changing the real file's `- clippy` to `- clippy # lint` returns 11 keys instead of 41.

**Impact:**
- `p2/README.md` directs verifiers to this function for the required set, so they would get an incomplete set reported as complete.
- With the truncated set, an honest manifest is refused with `checkout_job_attempt_binding`.
- A manifest that relabels the 30 dropped jobs under a surviving key is accepted. That run used the synthetic verifier, which allowlists whatever archive it is given. A real verifier would need its own check on job-to-key mapping.

**Correction:** find the one `required-gate` job inside the top-level `jobs:` mapping and consume its whole `needs` block. Raise on any line that isn't understood and on duplicate keys.

**Regression test:** each row above must return the full list or raise. The only negative test now is `'required-gate: {}'`, which has no list to truncate.

### 2. P2: several new refusals have no test that fails without them
**Location:** `.github/scripts/test_integration_checkout.py`

I disabled each check below in a scratch copy. All `test_integration*.py` (125) and `test_ci*.py` (113) tests still passed (executed).

| Check | Location | What goes unnoticed if it is lost |
|---|---|---|
| Run must be completed and successful | `integration_readers.py:427` | Failed or unfinished run |
| No required work finishing after the gate | `integration_readers.py:460` | Job completed after the gate |
| `executed` needs provider conclusion `success` | `integration_checkout.py:167` | Failed job certified as executed |
| All executed checkouts identical | `integration_checkout.py:178` | Jobs that tested different commits |
| Duplicate required keys | `integration_checkout.py:144`, `ci_plan.py` | Duplicated keys |
| Exactly two ordered parents | `ci_plan.py`, `tested_checkout` | Shallow or non-merge checkout |
| Legacy record shape and total member-size limit | `integration_checkout.py`, `archive_record` | Malformed or oversized archive |

The checks themselves work where I probed them. A failed run, a late job, divergent commits and a depth-1 clone were all refused.

One cause is that `test_producer_context_checkout_coverage_and_reuse_negatives` asserts only `Unavailable`. A mutation caught by a different check still passes; for example, disabling the tree or parent comparison leaves it green.

**Correction:** add one negative case per row, and assert the specific reason code in the mutation table.

## Optional improvements

- **Corrupt compressed archives (already present at base):** a corrupt DEFLATE member raises `zlib.error`, which `archive_record` (line 62) does not catch. The one-shot CLI then crashes with a traceback instead of recording a gap. LZMA raises `LZMAError` the same way. It does not fail open, and base raises the same error from the reader. The new function is a good place to convert both to `checkout_archive_invalid`.
- **Hidden edits:** `tested_checkout` accepts a file edited under `git update-index --assume-unchanged` (executed). Rejecting such index flags would strengthen the "clean" claim.
- **Fixture verifier:** `RawProducerVerifier` raises `KeyError` on a manifest of `{}`, so the fixture CLI exits 2 instead of reporting an unknown.
- **Docs:** `p2/README.md` could state the run-success and no-work-after-gate requirements.

## Checks performed

| Check | Result |
|---|---|
| `test_integration*.py` | 125 passed |
| `test_ci*.py` | 113 passed |
| All `.github/scripts` tests | 673 run, 1 failed, 1 skipped |
| `changes.py check` | 1593 fragments ok |
| `reproduce_services.py` against committed results | identical |
| `producer.json` against the fixture manifest | identical |
| `SHA256SUMS` (observe and p0) | all match |
| New test file at base | fails on import, because the module is absent |

The one failure is `test_tls_fuzz_smoke` (relative log directory). It also fails at base in this sandbox, and the PR does not touch it.

I did not run cargo tests or clippy, because the PR's own changes contain no Rust.

## Validation gaps

- I did not see GitHub CI or `required-gate` status for this head.
- I did not read the PR description or existing reviews, because the origin serves only the head ref.
- **Reruns:** I could not confirm whether GitHub lists `tested-tree` artifacts from both attempts after a full rerun. If it does, the reader refuses every full retry as ambiguous, although the contract describes full retries as supported.
- **Artifact name:** `plan` already uploads `tested-tree`, and the contract reuses that name for the future gate producer. Activation must resolve that collision.
