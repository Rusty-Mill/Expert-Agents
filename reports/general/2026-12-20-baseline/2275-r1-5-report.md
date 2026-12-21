<!-- general/2275-r1 run 5, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 87 s, 273624 tokens, $0.75 -->

The probes are finished, so I'm writing up the review now.

# Review: Rusty-Mill/rusty_mill PR 2275

- **Base:** `0ea8b3f8e04e81115679185decc34a0d4c54c2b7`
- **Head reviewed:** `029d2bfaa53df12ad1c86d782375bb7e32889e1c` (the fetched PR ref matches)

**Verdict: changes required**

## Blocking findings

### 1. P0: the seal gate passes when it cannot read its map or matches no rows
`.github/scripts/check_export_seals.sh:14-30`

The loop reads from `< <(tail -n +2 "$map")`. A failure inside a process substitution is never seen by the caller, and nothing counts the rows checked. `plan-tests` feeds `required-gate`, so this check guards merges.

**Trigger:** the map is missing, damaged or mismatched.

**Executed, in a scratch copy:**

| Input | Exit |
|---|---|
| `QUESTIONS.md` hand-edited, map intact | 1 (correct) |
| Same edit, `packs.tsv` deleted (`tail: cannot open…` is printed) | **0** |
| Same edit, `packs.tsv` without its final newline (`read` drops the last row) | **0** |
| `DECISIONS.md` hand-edited, map without a header (first row skipped) | **0** |
| `DECISIONS.md` hand-edited, map space-separated instead of tabbed | **0** |
| Map empty or header-only | **0** |
| Repo argument matches no row (`rusty-mill`) | **0** |

**Correction:**
- Refuse an unreadable map, and validate the header and the field count.
- Handle a final line with no newline (`|| [ -n "$row_repo" ]`).
- Fail when no row matched.

**Regression tests:** one per row above, each expecting a non-zero exit.

### 2. P0: a hand edit on the seal line passes
`.github/scripts/check_export_seals.sh:19-26`

Only the prefix and the text before the first `;` are examined; the rest of the last line is ignored. The README says CI fails when the seal over "the file's exact bytes" no longer matches, and the `ci.yml` comment says a hand edit breaks it.

**Trigger:** text added to the last line after the hash.

**Executed:** appending ` hand-added decision` to the last line of `DECISIONS.md` exits 0.

**Correction:** require the whole last line to equal the expected seal, including the 64-hex hash and the exact `; verify: … -->` suffix.

**Regression test:** a valid file with text appended after `-->` must fail.

### 3. P1: the PR deletes Nano's recorded decision `pi-hold-lifted` and restores the superseded hold
`docs/projects/wheelhouse/DECISIONS.md:23`

The base has a `pi-hold-lifted` row (2026-12-08, "Yes, lifted") that supersedes the "Code stays gated" part of `pi-tab-plan`. The head has no such row. `pi-tab-plan` is marked `open`, with nothing in "Superseded by", and says the hold "remains until Nano lifts it explicitly; no code PR".

**Source-traced:**
- Merge commit `029d2bfaa` says it kept the generated file and that the row "returns at the next regeneration". The file is the 2026-12-07 export, unchanged by the merge.
- `PORTFOLIO-TAB.md:4-6` still cites `DECISIONS.md pi-hold-lifted`, which no longer exists.
- An agent reading the log would stop #1707 work that Nano has released.
- The change fragment does not mention the loss. Its "behind the log" limitation does not say that a decision was dropped.

**Correction:** regenerate from the current log before merging. Confirm that the hold-lift row is present and that `pi-tab-plan` shows it is partly superseded.

**Regression test:** every decision key in the base file must still exist at the head. `pi-hold-lifted` is the only key that fails this today.

### 4. P2: the export reintroduces private identifiers that an earlier change removed
`docs/projects/wheelhouse/DECISIONS.md:8-23`

Commit `82e95a152` deliberately removed "private message and memory identifiers" from this file (`changes/2026-12-07-wheelhouse-scrub-ids.md`).

**Source-traced:**
- Distinct `mem_…` ids go from 1 at the base to 16 at the head.
- One `cmsg_…` id now appears on 7 lines. In the history of `docs/` and `changes/`, this PR is the first to add it.
- The PR's fragment does not mention the reversal.

**Trigger:** merging publishes the ids to `main`'s permanent history.

**Correction:** have the exporter omit or generalise these ids. Otherwise, get Nano's explicit decision to reverse the scrub and record it in the fragment.

**Regression test:** if the scrub stands, a check that this file contains no `cmsg_` or `mem_` ids.

### 5. P2: some generated rows are false, duplicated or cannot be cited
`docs/projects/wheelhouse/DECISIONS.md:20-23`

**Source-traced:**
- Lines 20 and 21 record the same pixel-drawing decision twice, both `open` and both with the key `—`. The header promises D-numbers, but these rows have no id to cite.
- Line 21 says the decision is "Not yet in the repo docs" and that `MILL-BOARD-TAB.md` has a cell-grid default. `MILL-BOARD-TAB.md:89-90` already records the pixel decision, and did so at the base.
- Lines 22 and 23 say "no remind-me id yet" directly beside a remind-me id.

**Correction:** fix these in remind-me (merge the duplicates, assign a key, update the stale text), then regenerate.

**Regression test:** a check that every row has a unique key other than `—`.

### 6. P2: the new merge gate has no tests
`.github/scripts/check_export_seals.sh`

CONTRIBUTING requires a happy path and at least one failure case for non-trivial logic. No `test_*` file in `.github/scripts` mentions this script or `packs.tsv`. The CI step only runs the happy path, so findings 1 and 2 went unnoticed.

**Correction:** add `test_check_export_seals.py`, which `plan-tests` discovers automatically. Cover a valid file, an edited body, a missing file, a missing seal, and the cases in findings 1 and 2.

### 7. P2: `PORTFOLIO-TAB.md` points to a section this PR removes
`docs/projects/wheelhouse/PORTFOLIO-TAB.md:7-8`

It cites `QUESTIONS.md`, section "Portfolio Intelligence tab". The generated file has no sections (source-traced).

**Correction:** cite PT2 to PT7 by id.

**Regression test:** a check that section names cited in the pack exist in the target file.

## Optional improvements

- Mention in the fragment that the board-setup note was dropped from `DECISIONS.md`.
- State in the README that the seal catches accidental edits only. Anyone can edit a file and recompute its hash.

## Promises that held

**Executed, exit 1 as intended:** edited body, line added after the seal, CRLF conversion, missing file and empty file.

**Source-traced:** all ten open questions (Q-MB1 to Q-MB4, PT2 to PT7) carried over with their recommendations. The answered-question notes moved with their wording intact.

## Checks

| Check | Result |
|---|---|
| `changes.py check` | Pass, 1471 fragments |
| Seal script on the head | Pass, exit 0 |
| `bash -n`, YAML parse, `git diff --check` | Pass |
| `lel_decisions.py check` | Pass |
| `.github/scripts` unit tests | 539 run, **1 failed**, 1 skipped |
| Cargo tests and clippy | Not run; no crate is touched |

The failure is `test_a_relative_log_directory_is_resolved_against_the_callers_directory` in `test_tls_fuzz_smoke.py`. It also fails here at the base, and the PR does not touch that test or its script, so I don't attribute it to this PR.

## Validation gaps

- I did not see GitHub CI or `required-gate` results for this head.
- `shellcheck` and `actionlint` are not installed here, so neither was run.
- I could not reach the remind-me store or exporter. I therefore could not confirm that the files match real exporter output, that `pi-hold-lifted` is in the log as the merge commit claims, or that `packs.tsv` matches its upstream copy.
- I did not have the PR description, so its claims are unchecked.
