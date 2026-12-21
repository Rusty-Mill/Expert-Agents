<!-- general/2275-r1 run 4, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 79 s, 211664 tokens, $0.64 -->

## Review of Rusty-Mill/rusty_mill PR 2275

- **Base:** `0ea8b3f8e04e81115679185decc34a0d4c54c2b7`
- **Reviewed head:** `029d2bfaa53df12ad1c86d782375bb7e32889e1c`. It matches the fetched `pull/2275/head`.

**Verdict: changes required**

The two generated files pass their seals. However, the CI check passes when it has verified nothing, and the regenerated decision log drops an owner decision that is already on `main`.

## Blocking findings

### 1. P0: the seal gate passes when it cannot read its map or checks no files
`.github/scripts/check_export_seals.sh:14,30,32`

**Trigger:** the map is missing, malformed or lacks matching rows. That is a narrow trigger. I graded it P0 because the step runs in `plan-tests`, which `required-gate` needs, so it guards merges.

**Cause:** the loop reads from `< <(tail -n +2 "$map")`. `set -euo pipefail` never sees a failure inside a process substitution, and nothing counts the files checked.

**Failure scenario (executed in a scratch copy).** Every case below exited 0:

| Input | Result |
|---|---|
| Map path does not exist (`tail: cannot open…` is printed) | passes |
| Map is a directory | passes |
| Map is empty | passes |
| Repo name typo (`rusty_mil`) | passes |
| Map separated by spaces instead of tabs | passes |
| `DECISIONS.md` hand-edited, its row removed from the map | passes |
| `DECISIONS.md` hand-edited, map has no header line (first row is skipped) | passes |
| `DECISIONS.md` hand-edited, last map row has no trailing newline (`read` drops it) | passes |

**Correction:**
- Read the map in the main shell and refuse if it is unreadable.
- Validate the exact header and the four fields in each row.
- Handle a final line without a newline (`|| [ -n "$row_repo" ]`).
- Fail when no rows match the repo.
- Ideally, also fail when a file carrying the seal marker is not listed in the map. That covers the removed-row case.

**Regression test:** one case per row above, each expecting a non-zero exit.

### 2. P1: the regenerated log deletes `pi-hold-lifted`, so it says #1707 is still on hold
`docs/projects/wheelhouse/DECISIONS.md:23`

**Trigger:** anyone reads the decision log at this head.

**Failure scenario (source-traced):**
- The base log has the row `pi-hold-lifted` (2026-12-08, Nano: "Yes, lifted"). It supersedes the "Code stays gated" part of `pi-tab-plan`. The head has no such row.
- The head still shows `pi-tab-plan` as `open`, with nothing in "Superseded by" and the text "Code stays gated… no code PR".
- An agent following this log would stop work that the owner has released.
- `PORTFOLIO-TAB.md:4-6` still cites `DECISIONS.md pi-hold-lifted`, which no longer exists.
- The merge commit admits the omission: the row "returns at the next regeneration". The PR's change fragment does not mention it.
- The new seal check passes on this stale file, and the README now forbids adding the row by hand.

**Correction:** regenerate from remind-me before merge, so that the row is present and `pi-tab-plan` shows what superseded it.

**Regression test:** check that every decision key in the base file is still in the generated file, or is explicitly listed as retired. At this head it should fail on `pi-hold-lifted`.

### 3. P2: the new gate has no tests
`.github/scripts/check_export_seals.sh`

**Trigger:** any later change to the script.

**Failure scenario (source-traced):** `CONTRIBUTING.md:16` asks for a happy path and at least one failure case for non-trivial logic. No `test_*` file mentions this script. CI only runs it on the valid files, so breaking its refusal logic would leave CI green.

**Correction and test:** add `test_check_export_seals.py`, which `plan-tests` discovers automatically. Cover a valid file, an edited body, a missing seal, a missing file, and the cases in findings 1 and 4.

### 4. P2: edits on the seal line itself are not detected
`.github/scripts/check_export_seals.sh:23-24`

**Trigger:** text is added after the hash on the last line.

**Failure scenario (executed):** I appended `hand-edited text` to the last line of `DECISIONS.md`, and the check exited 0. `${sealed%%;*}` discards everything after the first `;`. The README calls this "a seal over the file's exact bytes", and the fragment says CI "fails on a hand edit".

**Correction:** require the last line to equal the full expected seal line, including the `verify:` suffix.

**Regression test:** a file with trailing text on the seal line must be refused.

### 5. P2: the PR restores identifiers that `main` deliberately removed, without saying so
`docs/projects/wheelhouse/DECISIONS.md:8-23`

**Trigger:** merging this file.

**Failure scenario (source-traced):**
- Commit `82e95a152` removed "private message and memory identifiers" from this file. Its fragment, `changes/2026-12-07-wheelhouse-scrub-ids.md`, is still in the live change log.
- The base has no `cmsg_` identifiers and one `mem_` identifier. The head has the same `cmsg_` identifier seven times, plus 16 distinct `mem_` identifiers.
- The older fragment's claim about this file is now false, and this PR's fragment does not mention the reversal.

Other project packs do cite such identifiers, so this may be acceptable, but the reversal needs to be a stated decision.

**Correction:** export without the identifiers, or get the owner's agreement and state the reversal in this PR's fragment.

**Regression test:** if they stay private, check that generated files contain no `cmsg_` or `mem_` tokens.

### 6. P2: some generated rows and one link are wrong at this head

**Trigger:** reading these docs (all source-traced).

- **`DECISIONS.md:20-21`:** the pixel-tab decision appears twice as separate open rows, neither with a key. Row 21 says it is "Not yet in the repo docs" and describes a cell-grid default in `MILL-BOARD-TAB.md`. That note already records the pixel decision at line 89.
- **`DECISIONS.md:22`:** the source says "no remind-me id yet" and then gives a remind-me id. Line 23 has the same contradiction.
- **`PORTFOLIO-TAB.md:7-8`:** it points to the `QUESTIONS.md` section "Portfolio Intelligence tab", which this PR removes.

**Correction:** merge or supersede the duplicate in remind-me, fix the stale source text, regenerate, and update the pointer in `PORTFOLIO-TAB.md`.

**Regression test:** a docs check that cited decision keys and section names exist. It would also catch the dangling citation in finding 2.

## Optional improvements

- State in the script header that the seal catches accidental edits, not deliberate ones. Anyone can recompute the hash using the command in the file.
- The Wheelhouse README says "Docs and code never share a PR", and this PR mixes a CI script with docs. Consider splitting it or noting the exception.

## Checks performed

| Check | Result |
|---|---|
| `python3 .github/scripts/changes.py check` | Passed, 1471 fragments ok |
| Seal check on the committed files | Passed, exit 0 |
| Seal probes: edited body, removed seal, missing file | Correctly refused |
| `bash -n` on the script, and `git diff --check` | Passed |
| `lel_decisions.py check` | Passed |
| `.github/scripts` unit tests | 539 run, 1 failed, 1 skipped |
| Tests and clippy for a touched crate | Not applicable, no crate changed |

The failing test is `test_tls_fuzz_smoke…relative_log_directory…`. It fails the same way at the base in this sandbox, so this PR did not cause it. The PR adds no tests, so there were none to run at the base.

**Axes with no separate finding:**
- **Persistence:** the check keeps no state.
- **Authority:** covered by findings 2 and 5.
- **Ordering:** covered by finding 2, where a stale export replaced a newer decision.

## Validation gaps

- I could not see the live CI or `required-gate` result for this head.
- I had no access to the remind-me store. I could not confirm that `pi-hold-lifted` is saved there as the merge commit claims (`mem_6fb6125e`), or that a fresh export matches these files.
- I could not compare `packs.tsv` with its original in `rusty-remind-me`.
- `actionlint` and `shellcheck` were not run. `lint_workflows.py` needs an `actionlint` path that I did not supply, and `shellcheck` is not installed here.
- I did not see the PR description, because `origin` serves only the head ref.
