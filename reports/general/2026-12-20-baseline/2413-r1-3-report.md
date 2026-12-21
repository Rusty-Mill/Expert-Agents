<!-- general/2413-r1 run 3, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 318 s, 695176 tokens, $1.38 -->

**Verdict: changes required.** There are three P2 defects and no P0 or P1. I found no way to get unauthenticated evidence accepted at this head.

- **Repository and PR:** Rusty-Mill/rusty_mill #2413
- **Base:** `3e7ebcbc4dbcde9382d745f93d8c1e70ad37a5c2`
- **Reviewed head:** `3dd9812a33a27d2bb12efcaeddc0564baf03c2b3` (the fetched PR ref matches)
- **Scope:** the base is not an ancestor of the head; the merge base is `4841b69f6`. The Board and Wheelhouse "deletions" in the two-point diff are #2400, which landed on main later. This PR does not remove them, and the two merge cleanly. I reviewed the PR's single commit.

## Blocking findings

### 1. P2: `required_job_keys` silently returns a partial list
**Where:** `.github/scripts/ci_plan.py:241`

The docstring says "Unknown gate syntax fails closed". Instead, the regex takes the longest run of plain `- key` lines and ignores the rest of the list.

**Failure (executed):** the real gate has 41 keys. Each of these valid YAML edits returned a shortened list with no error:

| Edit in `needs` | Keys returned |
|---|---|
| `- clippy # lint` | 11 |
| Comment line, blank line or quoted `"ci-smoke"` after `clippy` | 12 |
| Comment line after `test` | 16 |

- **Trigger:** someone adds a comment, blank line or quoted entry to the gate's `needs` list.
- **CI may not notice:** with the comment after `test`, `test_required_gate_needs_every_other_job` and both the checkout and service test files still pass.
- **Impact:** this list is what a verifier is told to use to establish required coverage. With the shortened list, `verify_record` accepted a manifest covering only 11 keys when the provider's job list also lacked the dropped jobs.
- **Why not higher:** if the provider list is complete, the separate job-ID check refuses the manifest. The only current caller is the synthetic fixture.

**Correction:** parse the whole `needs` block up to the next key at the same indentation. Raise an error on any line that isn't recognised, or handle comments and blanks explicitly.

**Regression test:** for each edit above, at both an early and a late position, require either all 41 keys or `ValueError`.

### 2. P2: a failed gate is now "unknown", and nothing documents or tests this
**Where:** `.github/scripts/integration_readers.py:427-428`

**Failure (executed):** I set the run, check and gate job to `failure`.
- **Base:** `required_ci` returns a row with `conclusion=failure`, which the evaluator rejects as a red check.
- **Head:** it raises `latest_run_not_successful`. The service layer turns that into a gap and clears the snapshot's checks, review and state.

It still refuses, but a known red result can no longer be told apart from missing evidence. `docs/integration-observe/p2/README.md:73-74` still says the existing evaluator decides eligibility. The CI row in `docs/integration-observe/README.md:81` and the change fragment do not mention the change. Deleting the new check leaves the checkout and service tests green.

**Correction:** either pass the authenticated failed conclusion to the evaluator, or keep the refusal and document it in the README and fragment.

**Regression test:** a completed, failed latest run with a matching failed gate, asserting the chosen result.

### 3. P2: several new refusals have no test that guards them
**Where:** `.github/scripts/test_integration_checkout.py:87-109`, and the checks listed below

I removed each check in a scratch copy, and the checkout and service tests stayed green (executed):

| Check removed | Location |
|---|---|
| All executed jobs share one identical checkout | `integration_checkout.py:178` |
| Every required key is covered | `integration_checkout.py:177` |
| Required work finished before the gate | `integration_readers.py:460-461` |
| `tested_checkout` requires exactly two parents | `ci_plan.py:229` |
| Duplicate gate keys | `ci_plan.py:245` |
| Encrypted ZIP members, total member size | `integration_checkout.py:53`, `:57` |

The first two are central promises in the P2 README. The code does refuse those inputs today, so this is a coverage gap. The mutation table hides it by accepting any `Unavailable`: `omitted-gate-key`, for example, is refused as a job-binding error and never reaches the coverage check.

**Correction and tests:**
- Assert the specific error code for every mutation.
- Change only one job's `commit`.
- Add a required key with no receipt.
- Set one job's completion time after the gate.
- Call `tested_checkout` on a commit without two parents.
- Add cases for duplicate keys, encrypted members and total size.

## Optional improvements

- **Corrupt deflate data crashes the observer.** `zlib.error` is not caught at `integration_checkout.py:62`, so it escapes `observe_services` and no "unknown" observation is recorded. The base does the same, so it isn't blocking, but this handler is the natural place to fix it.
- **Artifact name clash.** The contract needs exactly one `tested-tree` artifact, produced by the gate job. The `plan` job already uploads that name on PRs. The activation notes should say how the gate's upload replaces it, including on reruns.

## Checks performed

| Check | Result |
|---|---|
| `test_integration_checkout.py` | 13 passed |
| `test_integration*.py` | 125 passed |
| `test_ci*.py` | 113 passed |
| All `.github/scripts` tests | 673 run, 1 failed, 1 skipped |
| `changes.py check` | Passed, 1593 fragments |
| `SHA256SUMS` | All entries match |
| `reproduce_services.py` against `service-results.json` | Identical |
| `producer.json` against the fixture | Matches |
| Merge with the base: checkout tests, service tests, checksums | Passed |
| New test file at the base | Fails on import because the module is absent, so it says nothing about individual tests |

The one full-suite failure is `test_a_relative_log_directory_is_resolved_against_the_callers_directory` in `test_tls_fuzz_smoke.py`. This PR doesn't touch that file. I did not run it at the base or find the cause.

I ran no cargo tests or clippy because the PR's own commit changes no Rust.

## Validation gaps

- I did not see GitHub's `required-gate` result for this head, or the PR description and comments, because the origin serves only the PR ref.
- **`cargo-shear`:** it is `continue-on-error`. If GitHub reports its job as `failure` inside a green run, that run can never satisfy the "executed means success" rule. The repository can't settle this.
- **Reruns:** I could not establish whether GitHub lists `tested-tree` artifacts from earlier attempts. If it does, reruns would be refused as ambiguous. The retry test models only one artifact.
- Real producer, upload and verifier behaviour is not implemented, as the PR states.
