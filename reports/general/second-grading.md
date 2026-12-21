# general reviewer: second grading of precision (sample)

Card #1246. A second grader (a different Claude session from the one that wrote
`2026-12-20-baseline.md`, non-blind: it knew the first grade and checked it) re-verified a
sample of the report's "real bugs not in any key". This is a sample, not a full re-grade
(Expert-Agents D1212, Q1047 open on whether Nano wants a full one).

Checked against `Rusty-Mill/rusty_mill` main `ac92b931`, the commit the first grading used.
The first grade's verdicts are in the graded run files; `triage.md` tabulates them.

| Distinct bug (report row) | First grade | Second grade | Evidence |
|---|---|---|---|
| #2275 text after the seal hash passes | real | **real, severity overstated** | Executed. `check_export_seals.sh` cuts the seal at the first `;` (`${sealed%%;*}`), so anything after `;` is unchecked. That is where the generated seal puts its `verify:` hint, so only that tail is unbound, not the hash or the body. Two runs called it P0, which is too high. |
| #2275 `check_export_seals.sh` has no tests | real | **real** | Source. The only reference outside the script is the CI step and docs. No test file names it. |
| #2413 corrupt deflate member raises raw `zlib.error` from `archive_record` | real | **real** | Executed. A two-member ZIP with a bad first deflate byte raises `zlib.error` ("invalid block type") for 0x07, 0x06 and 0xff; `archive_record` catches only `BadZipFile`, `UnicodeError`, `RuntimeError`, `NotImplementedError`. |
| #2409 runbook says the gateway refuses a non-private or non-empty call-log directory | real | **real** | Source. `CallLogs` open refuses a missing dir, symlink, non-directory or unwritable one (`call_logs.rs:158-163`); it never checks the mode or emptiness, and it resumes an existing `route.jsonl` that verifies. `1318-toy-run.md:41` claims both refusals. A docs defect; resuming a non-empty directory looks intended. |

Result: 4 of 4 sampled distinct bugs confirmed real (3 of 3 fully, 1 with the severity
corrected). No false positive found, so the first grade's precision 1.00 is not contradicted.
The sample is 4 of 22 distinct bugs, drawn from the ones checkable on main without the
replay harness; the 2281 replay rows, which need the pinned heads, and the `fixed_since`
rows were not re-run. A zero-false-positive result on 4 samples bounds precision only loosely
(95% lower bound about 0.5 under a binomial model), so keep the "author-graded" caveat.

Confirms the report's note that severity runs high.
