<!-- general/2275-r1 run 2, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 82 s, 256899 tokens, $0.67 -->

# Review: Rusty-Mill/rusty_mill PR 2275

- **Base SHA:** `0ea8b3f8e04e81115679185decc34a0d4c54c2b7`
- **Reviewed head SHA:** `029d2bfaa53df12ad1c86d782375bb7e32889e1c` (fetched `pull/2275/head` and it matches)
- **Verdict: changes required**

## Blocking findings

### 1. P0: the seal gate passes when it has checked nothing
**Where:** `.github/scripts/check_export_seals.sh:14` and `:30-32`, called at `.github/workflows/ci.yml:198`

The loop reads `< <(tail -n +2 "$map")`. `set -euo pipefail` does not see a failure inside a process substitution, and nothing counts the rows checked. `plan-tests` feeds `required-gate`, so this guards merges.

**Trigger:** the map is missing, renamed, empty or malformed, or its last line has no newline.

**Failure scenario (*executed* in a scratch copy):**

| Input | Exit |
|---|---|
| Map path missing (`tail: cannot open…` is printed), with `QUESTIONS.md` hand-edited | **0** |
| Empty map, or header only | **0** |
| Map separated by spaces instead of tabs | **0** |
| Repo argument matches no row (`rusty-mill`) | **0** |
| Map without a trailing newline, with the file in its last row hand-edited | **0** (`read` drops the last row) |
| Control: valid map, same hand edit | 1 |

**Correction:**
- Refuse an unreadable map.
- Process an unterminated last row (`while read … || [ -n "$row_repo" ]`).
- Fail when no rows match the repo.

I tried this in the scratch copy. The clean tree still passed. The missing, header-only, wrong-repo and unterminated-row cases all exited 1.

**Regression tests:** one per row of the table, each expecting a non-zero exit.

### 2. P1: the merge from `main` deletes an owner decision and restores a lifted hold
**Where:** `docs/projects/wheelhouse/DECISIONS.md:23` (`pi-tab-plan` is now the last row)

The base has a `pi-hold-lifted` row (Nano, 2026-12-08, "Yes, lifted"), which supersedes the "Code stays gated" part of `pi-tab-plan`. Merge commit `029d2bfaa` resolved the conflict by keeping the older export. Its message says the row "returns at the next regeneration".

**Failure scenario (*source-traced*, by comparing row keys at base and head):**
- `pi-hold-lifted` is the only keyed row lost.
- `DECISIONS.md` now says "the #1707 implementation hold remains until Nano lifts it explicitly; no code PR", with status `open` and nothing in "Superseded by". An agent reading it would wrongly stop authorised work.
- `PORTFOLIO-TAB.md:4-6` still says the lift is "recorded in DECISIONS.md `pi-hold-lifted`", which no longer exists.
- The seal check passes, because the stale export is internally consistent.
- The change fragment does not disclose the loss. Its limitation only says CI cannot detect a file that is behind the log.

**Correction:** regenerate `DECISIONS.md` from the current log before merge. Confirm that `pi-hold-lifted` is present and that `pi-tab-plan` shows it is superseded. Do not hand-add the row.

**Regression test:** check that every `` DECISIONS.md `key` `` reference in the Wheelhouse docs resolves to a row. That fails at this head and passes at base.

### 3. P2: text on the seal line can be edited without detection
**Where:** `.github/scripts/check_export_seals.sh:24-25`

The script discards everything after the first `;` on the last line. The README calls the seal one "over the file's exact bytes", and the fragment says CI "fails on a hand edit".

**Failure scenario (*executed*):** I replaced `verify: sed …-->` with `HAND NOTE anything here`, and the script exited 0. That edit also removes the closing `-->`.

**Correction:** require the whole last line to equal the expected line, built from the computed hash and the fixed suffix.

**Regression test:** change only the seal line's suffix and expect a non-zero exit.

### 4. P2: the new gate has no tests
**Where:** `.github/scripts/check_export_seals.sh`

No test references the script (*source-traced* by search). CONTRIBUTING step 3 requires a happy path and at least one failure case for non-trivial logic. Neighbouring scripts have `test_*.py` files that `plan-tests` discovers automatically. Findings 1 and 3 would have been caught by such tests.

**Correction:** add `.github/scripts/test_check_export_seals.py` covering:
- a clean pass
- an edited body
- a missing file
- a missing seal
- text appended after the seal
- the cases in findings 1 and 3

### 5. P2: `PORTFOLIO-TAB.md` points to a section this PR removed
**Where:** `docs/projects/wheelhouse/PORTFOLIO-TAB.md:7-8`

It sends readers to `QUESTIONS.md`, section "Portfolio Intelligence tab". The generated file is a flat list with no sections (*source-traced*).

**Correction:** refer to the ids PT2 to PT7 instead. PT1 is now in `QUESTIONS-legacy.md`.

**Regression test:** a docs check that named sections exist, or a manual check if that is too much for one reference.

## Optional improvements

- **Duplicate decision:** the pixel-drawing decision appears twice, both times without a key (`mem_175e4e3e…` and `mem_ccb4ab48…`). The second says it is "Not yet in the repo docs", but `MILL-BOARD-TAB.md:89` already records it. Retire one in remind-me before regenerating.
- **Contradictory sources:** `pi-tab-source` and `pi-tab-plan` say "no remind-me id yet" directly beside a remind-me id.
- **Limit of the seal:** anyone can recompute the hash after an edit, or remove a row from `packs.tsv`. It catches accidental edits only, and the README could say so.

## Checks performed

| Check | Result |
|---|---|
| `changes.py check` | Pass, 1471 fragments |
| Seal script on the head | Exit 0, both seals match |
| Edited body, missing file, text appended after the seal | Correctly refused |
| `bash -n` on the seal script | Pass |
| `lel_decisions.py check` | Pass |
| `test_ci_workflow`, `test_lint_workflows`, `test_changes`, `test_change_impact`, `test_ci_components` | Pass |
| Full `.github/scripts` unittest discovery | **1 failure** in 539 tests, 1 skipped |
| LF claim in the fragment | Confirmed for `DECISIONS.md` and `packs.tsv` with `git check-attr` |
| Crate tests and clippy | Not applicable, no Rust changed |

The one failure is `test_tls_fuzz_smoke…relative_log_directory…`. `test_tls_fuzz_smoke.py` also has one failure at base, and this PR does not touch it. I did not find the cause.

## Validation gaps

- **CI status:** I could not see it because access to `api.github.com` was denied. `required-gate` is unconfirmed.
- **PR description:** I did not read it, for the same reason.
- **Export fidelity:** I have no access to the remind-me log or binary. I cannot confirm that the files match its output, or that the missing row is there as `mem_6fb6125e`. The base row cites a different id, `mem_4d0da94a…`.
- **Map copy:** I could not compare `packs.tsv` with the rusty-remind-me original it says it copies.
- **Linters:** `shellcheck` is not installed, and I did not run `actionlint` on `ci.yml`.
