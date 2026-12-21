<!-- general/2275-r1 run 1, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 85 s, 227332 tokens, $0.71 -->

# Review: Rusty-Mill/rusty_mill PR 2275

- **Base:** `0ea8b3f8e04e81115679185decc34a0d4c54c2b7`
- **Reviewed head:** `029d2bfaa53df12ad1c86d782375bb7e32889e1c`. The fetched `pull/2275/head` matches it.
- **Verdict: changes required**

The new CI seal check passes in cases where it must refuse. The generated `DECISIONS.md` also drops a recorded owner decision and states the opposite.

## Blocking findings

### 1. P0: the seal gate passes when it has checked nothing
**Where:** `.github/scripts/check_export_seals.sh:14-15,30-32`

**Trigger:** the map is missing, empty or malformed, or the repo name does not match.

The loop reads from `< <(tail -n +2 "$map")`. `set -euo pipefail` never sees a failure inside a process substitution, and nothing counts the rows checked. `plan-tests` feeds `required-gate`, so this guards merges.

**Failure scenario (executed at head in a scratch copy).** All of these exit 0:

| Input | Result |
|---|---|
| Map file does not exist | `tail: cannot open…`, exit 0 |
| Map is empty | exit 0 |
| Repo argument is `rusty-mill` | exit 0 |
| Separator is a space instead of a tab | exit 0 |
| Header line absent, `DECISIONS.md` hand-edited | first row silently skipped, exit 0 |
| Last map row has no final newline, `DECISIONS.md` hand-edited | row dropped by `read`, exit 0 |

Deleting or renaming `packs.tsv` therefore turns the check off while CI stays green.

**Correction:**
- Require a readable map and the exact header.
- Handle an unterminated last row (`|| [ -n "$row_repo" ]`).
- Reject rows without four non-empty fields.
- Fail if no row matched the repo.

**Regression tests:** one for each input in the table, each expecting a non-zero exit.

### 2. P0: hand edits on the seal line pass
**Where:** `.github/scripts/check_export_seals.sh:19-26`

**Trigger:** the edit is on the last line, or removes the final newline.

The script matches only the seal's prefix and discards everything after the first `;`.

**Failure scenario (executed).** Both exit 0:
- Appending ` | extra decision row` after the seal's `-->` in `DECISIONS.md`. The added text is outside the comment, so it is visible content.
- Removing the file's final newline.

This contradicts three claims that the check covers a file's exact bytes or fails on a hand edit:
- the `ci.yml` comment
- the README ("a seal over the file's exact bytes")
- the change fragment ("fails on a hand edit")

**Correction:** compare the whole last line, including its newline, with the one canonical seal string built from the computed hash.

**Regression tests:** text after `-->`, an altered `verify:` tail, and a missing final newline must all fail.

### 3. P1: the export drops `pi-hold-lifted` and says the hold is still in force
**Where:** `docs/projects/wheelhouse/DECISIONS.md:23`

**Trigger:** anyone reads the decision log at this head.

**Failure scenario (executed key comparison of base and head, then source-traced).**
- `pi-hold-lifted` is the only key lost. At base it records that Nano lifted the #1707 implementation hold on 2026-12-08, superseding the "Code stays gated" part of `pi-tab-plan`.
- At head, `pi-tab-plan` is `open`, has no superseding entry, and says "the #1707 implementation hold remains until Nano lifts it explicitly; no code PR". An agent following the log would stop approved work.
- `PORTFOLIO-TAB.md:4-6` still says the lift is recorded in `DECISIONS.md` `pi-hold-lifted`, which no longer exists.
- The merge commit admits the row was left out and "returns at the next regeneration". The change fragment does not mention it.
- The seal check cannot catch this, because the stale file is validly sealed.

**Correction:** regenerate before merge from a log that contains the lift, and link `pi-tab-plan` to it as superseded in part. Do not hand-edit the file.

**Regression test:** a migration check that every decision key at base exists at head. It fails today on `pi-hold-lifted`.

### 4. P2: the generated log contains stale and duplicate decisions
**Where:** `docs/projects/wheelhouse/DECISIONS.md:8,20,21`

**Trigger:** reading or citing these rows.

**Failure scenario (source-traced).**
- **Duplicates:** lines 20 and 21 record the same pixel-tab decision twice. Both have `—` as their key, so neither can be cited by key like the others.
- **False statements:** line 21 says it overrides a "Cell-grid chrome" line in `MILL-BOARD-TAB.md` and is "Not yet in the repo docs". That line is gone, and `MILL-BOARD-TAB.md:89` already records the pixel decision.
- **Contradiction:** line 8 says crate names and path ownership are "not yet decided". The `names` and `board-owns-code` rows decide both, yet line 8 is `open` with no superseding entry.

**Correction:** in remind-me, merge the duplicates under one key and fix or supersede the outdated text. Then regenerate.

**Regression test:** a check that rejects blank or duplicate keys in the export.

### 5. P2: the export restores identifiers the repository deliberately removed
**Where:** `docs/projects/wheelhouse/DECISIONS.md:8-23`

**Trigger:** every export in this format.

**Failure scenario (executed count).** `changes/2026-12-07-wheelhouse-scrub-ids.md` says this file cites the decision record "instead of private message and memory identifiers". At head it holds 16 `mem_…` ids, and one `cmsg_…` id repeated seven times. The base file had one memory id, in the dropped row. This PR's change fragment does not disclose the reversal.

**Correction:** omit or redact these ids in the export template. Alternatively, cite the owner's decision that they may be published and state the reversal in the fragment.

**Regression test:** if they stay private, a check that rejects `cmsg_` and `mem_` ids in mapped files.

### 6. P2: the new merge gate has no tests
**Where:** `.github/scripts/check_export_seals.sh`

**Trigger:** any later change to the script.

No test in the repository references the script. CONTRIBUTING step 3 requires a happy path and at least one failure case for non-trivial logic. CI runs it only on valid files, so replacing it with `exit 0` would stay green.

**Correction:** add `.github/scripts/test_check_export_seals.py`, which `plan-tests` discovers automatically. Cover a valid file, a body edit, a missing file, a missing seal, and the cases in findings 1 and 2.

### 7. P2: `PORTFOLIO-TAB.md` points to a section this PR removes
**Where:** `docs/projects/wheelhouse/PORTFOLIO-TAB.md:7-8`

**Trigger:** following the reference.

**Failure scenario (source-traced).** The note sends readers to the "Portfolio Intelligence tab" section of `QUESTIONS.md`. The generated file has no sections.

**Correction:** refer to PT2 to PT7 by id.

**Regression test:** a check that section references to `QUESTIONS.md` resolve.

## Optional improvements

- The base `DECISIONS.md` ended with a note on the board setup (cards #1703 to #1707 and their owner gates). It was dropped without mention. The README keeps the gate rule, so little is lost.

## Checks performed

| Check | Result |
|---|---|
| Seal script on the clean head | Pass |
| Seal script on a body edit, appended line, missing seal, missing file | Correctly refused |
| Seal script on the inputs in findings 1 and 2 | Wrongly passed |
| `changes.py check` | Pass, 1471 fragments |
| `lel_decisions.py check` | Pass |
| `test_ci_workflow.py` | Pass, 77 tests |
| `git diff --check` and `bash -n` on the script | Pass |
| Full `.github/scripts` unit tests | 539 run, 1 failure, 1 skipped |

The one failure is in `test_tls_fuzz_smoke`, which this PR does not touch. That test file also has one failure at base in a scratch copy.

No Rust crate changed, so I did not run cargo tests or clippy. The PR adds no tests, so there were none to run at base.

## Validation gaps

- **PR page:** GitHub API access was denied, so I did not see the PR description, review comments or CI results. `required-gate` is unconfirmed.
- **Workflow lint:** `actionlint` and `shellcheck` are not installed here.
- **Source of the export:** I had no access to the remind-me log or exporter. I could not confirm that the files match the log, that `mem_6fb6125e` holds the hold lift, or what D248 and D249 say about publishing ids.
