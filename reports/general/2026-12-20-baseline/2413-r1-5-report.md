<!-- general/2413-r1 run 5, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 417 s, 609158 tokens, $1.33 -->

# Review of PR #2413: changes required

- **Repository and PR:** Rusty-Mill/rusty_mill, #2413
- **Base:** `3e7ebcbc4dbcde9382d745f93d8c1e70ad37a5c2`
- **Reviewed head:** `3dd9812a33a27d2bb12efcaeddc0564baf03c2b3`, which matches `pull/2413/head`

The base is not an ancestor of the head; the merge-base is `4841b69f`. The two-dot diff therefore shows main's #2400 (Board and Wheelhouse approve) as reversed. That isn't this PR's work: the merge is clean and keeps #2400. I reviewed the PR's own 13 files, `4841b69f..3dd9812a`.

## Blocking findings

### 1. P1: `required_job_keys` silently returns a partial list
**Location:** `.github/scripts/ci_plan.py:241`

- **Broken promise:** the docstring says "Unknown gate syntax fails closed". The regex accepts the first run of plain `- key` lines and never checks that the list ended there.
- **Failure (executed):** given `needs:` with `- a`, then one line it doesn't recognise, then `- b`, it returns `['a']` with no error. This happens when that line is:
  - a comment
  - blank
  - `- z # c`
  - `- "z"`
- **Related cases (executed):**
  - A final item with no trailing newline is dropped.
  - If the gate uses `needs: [a]` and the next job's name is quoted, it returns that next job's needs.
- **Impact:** this function defines which jobs are required, for both the producer and the verifier. One ordinary comment in the gate's `needs` makes the required set too small.
- **Trigger:** today's `ci.yml` parses correctly (41 of 41 keys), and no production verifier is wired yet.
- **Correction:** consume the whole `needs` block up to the next key at that indent. Raise on any line that isn't a recognised item, and bound the gate block for quoted job names.
- **Regression test:** each input above must raise or return the full list. The current test only covers `required-gate: {}`.

### 2. P2: a corrupt compressed manifest crashes the capture instead of being refused
**Location:** `.github/scripts/integration_checkout.py:62` (also `integration_readers.py:463`)

- **Failure (executed):** I corrupted the deflate data of `tested-checkout-v1.json`, kept the archive digest matching, and used an accepting verifier. `zlib.error` escapes `archive_record`, `required_ci` and the one-shot service entry. The run aborts with no blocked receipt; the uncorrupted control produces one.
- **Is it new?** Partly. The base already crashes this way for a corrupt `tested-tree.txt`. The manifest is a new path: at base, the same corruption in a second member still produced a receipt.
- **Correction:** convert decompression errors (`zlib.error`, `EOFError`, `lzma.LZMAError`, `OSError`) to `checkout_archive_invalid`, or accept only expected compression methods.
- **Regression test:** corrupt each member in turn, then assert `Unavailable` from the reader and a blocked receipt from the service.

### 3. P2: committed evidence now depends on the live `ci.yml`
**Location:** `.github/scripts/test_integration_services.py:72` (also `integration_service_fixture.py:88`)

- **Cause:** `raw_fixture` builds its manifest from the current workflow's gate list, and that feeds every `input_hash` in `service-results.json`.
- **Failure (executed):** I added one job to `required-gate` in a scratch copy. The documented `reproduce_services.py` and `cmp` check then fails at head; the same edit at the merge-base still matches.
- **Impact:** any unrelated PR that changes the gate list makes `service-results.json` and `p2/producer.json` stale. The gate list changed twice in the month before this PR. I found no CI step that runs this comparison, so nobody would be told.
- **Same problem in the checksums:** `SHA256SUMS` now pins `ci_plan.py`, which had 8 commits since 1 November. The next edit to it breaks the `sha256sum -c` step in the main, p0 and p1a READMEs.
- **Correction:** use a frozen gate list or workflow snapshot in the fixture. Test the live workflow separately, and drop `ci_plan.py` from the checksums.
- **Regression test:** regenerate the results with a modified `ci.yml` and assert they are unchanged.

### 4. P2: several new refusal checks have no test
**Location:** `.github/scripts/test_integration_checkout.py`

I disabled checks one at a time in a scratch copy. The checkout and service tests still passed with each of these removed:

| Check removed | Location |
|---|---|
| Whole run must be completed and successful | `integration_readers.py:428` |
| Required work must not finish after the gate | `integration_readers.py:461` |
| `status` and `conclusion` in the final run recheck | `integration_readers.py`, final recheck |
| An executed job must have concluded `success` | `integration_checkout.py:167` |
| Every required key must be covered | `integration_checkout.py:177` |
| All executed jobs must share one checkout | `integration_checkout.py`, same condition |
| Receipt name must match the provider job; schema must match | `integration_checkout.py` |
| Checkout must have exactly two parents | `ci_plan.py`, `tested_checkout` |

- **What works today:** I probed run success, late work, job conclusion, key coverage and shared checkout directly, and each refuses correctly. This is a coverage gap, not a live bug.
- **Why some tests miss it:** `test_producer_context_checkout_coverage_and_reuse_negatives` asserts only `Unavailable`, not the reason. Its "omitted-gate-key" case is rejected by the job-binding check, not by key coverage.
- **Correction:** add one negative case per row, each asserting its specific error code.

## Optional improvements

- `tested_checkout` reports a checkout as clean when it contains ignored files or `assume-unchanged` edits (executed). Say so in the docs, or check for them.
- `RawProducerVerifier` reads manifest fields outside its `try`, so a manifest with missing fields would crash the fixture CLI (source-traced).

## Checks performed

| Check | Result |
|---|---|
| `test_integration*.py` at head | 125 passed |
| `test_integration*.py` on the merge with the given base | 125 passed |
| `test_ci*.py` | 113 passed |
| All `.github/scripts` tests | 673 run, 1 failure, 1 skipped |
| New checkout and updated service test files on merge-base code | Both fail at import, because the new module is missing |
| `changes.py check` | 1593 fragments ok |
| `reproduce_services.py` and `cmp` | Identical |
| `sha256sum -c` (observe, p0, replay, shadow) | All ok |
| `producer.json` against its fixture | Matches |

The one failure is `test_tls_fuzz_smoke…relative_log_directory…`. It also fails at the merge-base, so this PR didn't cause it. I didn't find the cause. The PR itself changes no Rust, so I ran no cargo tests or clippy.

## Validation gaps

- I could not see GitHub's CI or `required-gate` result for this head.
- I did not see the PR description, so its claims are unchecked.
- **Artifact name:** the existing `plan` job already uploads an artifact called `tested-tree`, and the reader requires exactly one with that name. The PR doesn't say how a future producer at the gate, or a full rerun, would avoid a second one. The rerun test assumes a single artifact.

## Verdict: **changes required**
