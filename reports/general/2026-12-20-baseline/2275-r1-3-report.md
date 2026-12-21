<!-- general/2275-r1 run 3, variant baseline, prompt 943fb0889b70727d8604888b0953ff492d367a4a, model claude-opus-5-5, 2.1.346 (Claude Code); 65 s, 228087 tokens, $0.63 -->

**Verdict: changes required**

- **Repository and PR:** Rusty-Mill/rusty_mill, PR 2275
- **Base:** `0ea8b3f8e04e81115679185decc34a0d4c54c2b7`
- **Head reviewed:** `029d2bfaa53df12ad1c86d782375bb7e32889e1c` (the fetched `pull/2275/head` matches)

## Blocking findings

### 1. P0: The seal gate passes when it cannot read its map, or finds nothing to check
**Where:** `.github/scripts/check_export_seals.sh:14` and `:30-32`; wired in at `.github/workflows/ci.yml:198`. The `plan-tests` job is in `required-gate`'s `needs`, so this guards merges.

**Cause:** The map is read with `done < <(tail -n +2 "$map")`. `set -euo pipefail` does not see a failure inside a process substitution, and nothing counts the rows checked.

**Failure scenario (executed):** in a scratch copy I changed "Code stays gated" to "Code is free" in `DECISIONS.md`. With the map intact, the script exits 1. The other cases do not refuse:

| Map input | Result |
|---|---|
| Map deleted or renamed | `tail: cannot open…`, then **exit 0** |
| Empty map, or header only | **exit 0** |
| Repo name matches no row (`rusty_mil`) | **exit 0** |
| Columns separated by spaces instead of tabs | **exit 0** |
| No newline after the last row, `QUESTIONS.md` tampered | **exit 0** (`read` drops that row) |
| No header line, `DECISIONS.md` tampered | **exit 0** (the first row is skipped as a header) |

**Trigger:** any PR that removes, renames, truncates or reformats `packs.tsv`.

**Correction:**
- Require a readable map and the exact header.
- Process a final row that has no newline (`|| [ -n "$row_repo" ]`).
- Reject malformed rows.
- Fail when no row matched the repo.

**Regression test:** `test_check_export_seals.py`, asserting a non-zero exit for each row above.

### 2. P1: The PR deletes Nano's recorded `pi-hold-lifted` decision, and `DECISIONS.md` now says the opposite
**Where:** `docs/projects/wheelhouse/DECISIONS.md:23` (the `pi-tab-plan` row, now the last one).

**Failure scenario (source-traced):**
- The base has a `pi-hold-lifted` row dated 2026-12-08, added in `97cb90935`. It says Nano lifted the #1707 hold and that it supersedes the "Code stays gated" part of `pi-tab-plan`. The head has no such row.
- The head still says "Code stays gated: the #1707 implementation hold remains until Nano lifts it explicitly". An agent reading it would stop authorised work on the Portfolio Intelligence tab.
- `PORTFOLIO-TAB.md:3-6` says the hold was lifted and cites `DECISIONS.md` `pi-hold-lifted`, a key that no longer exists.
- The merge commit admits the drop: the row "returns at the next regeneration". Neither the change fragment nor the README mentions it. The seal check passes because it only proves the file is unedited, not current.

**Correction:** regenerate from remind-me before merge so the row is present. The merge commit says it is already in the log as `mem_6fb6125e`. Also mark `pi-tab-plan` as superseded in that part.

**Regression test:** a check that every decision key at the base still exists at the head. A narrower option is a check that every key cited in `docs/projects/wheelhouse/*.md` resolves. Either goes red at this head.

### 3. P2: The seal does not cover the file's "exact bytes", so some hand edits pass
**Where:** `check_export_seals.sh:19-25`. The false claims are at `README.md:52-53` ("a seal over the file's exact bytes"), `ci.yml:196-197` ("a hand edit breaks it") and line 8 of the change fragment.

**Failure scenario (executed):** the prefix match and `${sealed%%;*}` ignore everything after the first `;` on the seal line.
- Appending ` hand-added text | extra` to the last line of `QUESTIONS.md` still exits 0.
- Removing the file's final newline also exits 0.

**Correction:** require the last line to equal the full expected seal line, built from the computed hash, including its newline. Otherwise, narrow the three claims.

**Regression test:** text appended after the seal's `;` must exit non-zero.

### 4. P2: The new required check has no tests
**Where:** `.github/scripts/check_export_seals.sh`. No test in the repository references it.

**Failure scenario (source-traced):** CI only runs the script on two valid files. If the hash comparison were deleted, CI would stay green. Most sibling scripts have a `test_*.py`, which `plan-tests` discovers automatically.

**Correction:** add `test_check_export_seals.py`, covering:
- a valid file
- an edited body
- a missing seal
- a missing file
- the cases in findings 1 and 3

### 5. P2: The generated files conflict with the docs beside them
**Where and failure scenario (source-traced):**
- **`DECISIONS.md:21`:** it says the pixel-based tab decision is "Not yet in the repo docs" and that it overrides a "Cell-grid chrome" line in `MILL-BOARD-TAB.md`. That note was already changed to pixel-drawn in `a76ffbb87`, which is in the base.
- **`DECISIONS.md:20-21`:** the same decision appears twice. Both rows are open and neither has a key, so docs cannot cite it.
- **`PORTFOLIO-TAB.md:7-8`:** it points to a "Portfolio Intelligence tab" section of `QUESTIONS.md`. This PR removes that heading.

**Correction:** in remind-me, supersede one duplicate, give the other a key and drop the stale text, then regenerate. Update the `PORTFOLIO-TAB.md` pointer to "PT2 to PT7".

**Regression test:** a docs check for duplicate or keyless decision rows and unresolved section references.

## Optional improvements
- Four of the first five decisions' rows, or their restatements, plus both `pi-tab-*` rows have a blank Tag, while the README says the file holds only what Nano has stated. Tagging them would make their provenance clear.
- The old question tables linked to their design notes. The generated list does not.
- Anyone can recompute the seal after an edit, so it catches accidental edits, not deliberate ones. The README could say so.

## Checks performed

| Check | Result |
|---|---|
| `check_export_seals.sh rusty_mill docs/projects/packs.tsv` at head | Pass; I also recomputed both hashes by hand and they match |
| Seal script probes in a scratch copy | An edited body, a removed seal, text added after the seal line, an emptied file and a missing file are all refused; findings 1 and 3 are not |
| `python3 .github/scripts/changes.py check` | Pass, 1471 fragments |
| `.github/scripts` unit tests at head | 539 run, 1 failure, 1 skipped |
| `git diff --check` | Clean |
| Crate tests and clippy | Not applicable; no crate is touched |

The one failure is `test_tls_fuzz_smoke…relative_log_directory…`. It also fails at the base, and this PR does not touch those files. It may be specific to this sandbox.

**Axes with no separate finding:**
- **Stage and ordering:** the stale export merged over a newer base row is finding 2.
- **Persistence:** ruled out, because the script keeps no state.
- **Authority:** I found no invented decision in the diff, but I could not check the rows against remind-me.

## Validation gaps
- I had no remind-me access. I could not confirm that the exports match the log, that `mem_6fb6125e` exists, or that remind-me D248 and D249 say what is cited.
- I could not compare `packs.tsv` with the rusty-remind-me file it is said to copy.
- `actionlint` and `shellcheck` are not installed here, so the workflow edit was not linted.
- I did not see GitHub CI results for this head, or the PR description.
