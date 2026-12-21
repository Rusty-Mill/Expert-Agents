<!-- general/2413-r1 run 1, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 584 s, 659640 tokens, $1.28 -->

# Review: Rusty-Mill/rusty_mill PR 2413

- **Base:** `3e7ebcbc4dbcde9382d745f93d8c1e70ad37a5c2`
- **Reviewed head:** `3dd9812a33a27d2bb12efcaeddc0564baf03c2b3` (fetched PR ref matches)
- **Verdict: changes required**

**Scope:** the base is not an ancestor of the head; their merge base is `4841b69f`. The board and Wheelhouse deletions in `git diff base head` are commits that landed on `main` after the fork, not reverts. A trial merge is clean and changes only this PR's 13 files. I reviewed those.

## Blocking findings

### 1. P1: `required_job_keys` returns a shortened required-job list instead of refusing
**Location:** `.github/scripts/ci_plan.py:241`

The docstring says "Unknown gate syntax fails closed". The regex instead captures the leading run of plain `      - key` lines and ignores whatever follows.

**Trigger:** a comment line, trailing comment, blank line, quoted key or trailing space inside the gate's `needs` list. None is there today.

**Failure scenario (executed):**

| Edit to the gate's `needs` in `ci.yml` | Result |
|---|---|
| None | 41 keys, matches the YAML parse |
| `# lint` line before `- clippy` | 11 keys, no error; `clippy`, `test` and 28 others dropped |
| Blank line after `- clippy` | 12 keys, no error |
| `# monitors` line after `- test` | 16 keys; all `test_integration*` and `test_ci*` tests still pass |
| Two `needs:` blocks, or an earlier `required-gate:` under `env:` | First one wins, no error |

- With the 11-key list, a run and manifest covering only those 11 jobs were **accepted** as complete. So was a `test` receipt labelled `fmt`.
- An honest manifest that includes the `test` job is refused, so the same bug also blocks valid evidence.
- No live verifier is wired up, so nothing in production is exposed today. This helper is the documented source of the required set for a future one.

**Correction:** parse the whole `needs` block of the single `jobs.required-gate`. Either accept comments and blank lines explicitly, or raise on any line that isn't understood. Also raise on a duplicate gate or duplicate `needs`.

**Regression test:** for each variant above, assert either the full 41 keys or `ValueError`. Also assert that the real file's keys equal every job except `required-gate`. The current test only checks that `plan` and `test` are present.

### 2. P2: a corrupt compressed archive crashes the observer instead of being refused
**Location:** `.github/scripts/integration_checkout.py:62` (also `integration_readers.py:463`)

`archive_record` turns bad archives into `checkout_archive_invalid`, but its `except` list omits `zlib.error`, which is not a `ValueError`. The reader and service handlers don't catch it either.

**Failure scenario (executed):**
- I used a ZIP with a valid directory, a matching SHA-256 digest and damaged deflate data in `tested-checkout-v1.json`.
- `required_ci` raised a raw `zlib.error`, which escaped `observe_services`. Only the lock file was left: no ledger entry, gap or checkpoint.
- Corrupt stored and LZMA members are refused correctly. BZ2 raises `OSError`, which the service layer handles.
- The base has the same escape for the legacy member. This PR moves that handling into a new function that promises rejection, and adds a second member that can trigger it.

**Correction:** catch `zlib.error`, `OSError` and `EOFError` in `archive_record`, and raise `checkout_archive_invalid`.

**Regression test:** use a corrupt-deflate archive with a matching digest. Assert `Unavailable` from `required_ci`, and a recorded gap from `observe_services`.

### 3. P2: many of the new refusals have no test that exercises them
I disabled each check in turn and ran the checkout, services and observe test modules. All of these stayed green (executed):

| Location | Untested refusal |
|---|---|
| `ci_plan.py:230` | Checkout without exactly two parents (`tested_checkout_two_ordered_parents_required`) |
| `ci_plan.py:246` | Duplicate gate keys |
| `integration_readers.py:428` | Latest run not completed or not successful |
| `integration_readers.py:436` | Invalid artifact ID |
| `integration_readers.py:461` | Required work finishing after the gate |
| `integration_checkout.py:53` | Combined member size over budget |
| `integration_checkout.py:64` | Malformed legacy record |
| `integration_checkout.py:147` | Duplicate provider job IDs |
| `integration_checkout.py`, job binding check | Wrong job head or incomplete status |
| `integration_checkout.py:167` | An `executed` receipt for a job that did not succeed |
| `integration_checkout.py:177` | Required key with no receipt (`covered != set(keys)`) |
| `integration_checkout.py:177` | No executed job at all |
| `integration_checkout.py:178` | Executed jobs with different checkouts |

- The `omitted-gate-key` and `omitted-job` cases don't cover the `covered` check, because other conditions reject them first.
- Several of these are headline promises in `p2/README.md`: a successful provider job, identical checkouts and two ordered parents.

**Correction and regression tests:** add one case per row that is otherwise valid, and assert the specific reason code. The main mutation test uses a bare `assertRaises(Unavailable)`, so a fixture that fails for another reason still passes.

## Optional improvements

- **Key and job name:** `verify_record` accepts two receipts with swapped `key` values (executed). The docs leave this to the verifier, but `ProducerRequest` could say so explicitly.
- **Red gates:** a failed gate now reports `unsupported_service_read:latest_run_not_successful`. The base returned a CI row with `conclusion: failure`. Both block, but the new reason reads as a missing capability.
- **Generated evidence:** `service-results.json` now depends on the live `ci.yml` job list, and `SHA256SUMS` pins `ci_plan.py`. Unrelated CI edits will break the documented `cmp` and checksum steps, and I found no CI test that would flag it.

## Checks performed

| Check | Result |
|---|---|
| `test_integration_checkout.py` at head | 13 passed |
| `test_integration*.py` | Head: 125 passed. Base: 112 passed |
| `test_ci*.py` | 113 passed at head and at base |
| All `.github/scripts` tests | Head: 673 run, 1 failure, 1 skipped. Base: 660 run, same failure (`test_tls_fuzz_smoke`, relative log directory) |
| New test files run at base | Both fail on import (`integration_checkout` missing), so that alone doesn't show which behaviour each test guards |
| `changes.py check` | 1593 fragments ok |
| Integration `SHA256SUMS` files (4) | All match |
| `reproduce_services.py` against `service-results.json` | Identical |
| `p2/producer.json` against the fixture | Identical |

**Axes with no finding:**
- **Authority:** the default verifier is unavailable. The repository's tests for replayed, wrong-binding and asserted verification capabilities pass.
- **Ordering:** a later attempt and a job finishing after the gate were both refused in my probes.
- **Persistence:** apart from finding 2, the ledger code is unchanged.

## Validation gaps

- I did not see GitHub CI or `required-gate` status for this head.
- I did not read the PR description, because the origin serves only the PR ref. Claims made only there are unchecked.
- I did not run cargo tests or clippy, because the PR's own changes touch no Rust.
- How GitHub lists same-named `tested-tree` artifacts across reruns is unverified. The reader refuses if more than one is listed, so retries may never produce usable evidence.
