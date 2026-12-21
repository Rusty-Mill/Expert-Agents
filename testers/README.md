# Testers

A tester is the test-writing side of an expert (D17, shape D35): it takes a defect class, a stage or
a change in its domain and writes the tests and corpus programs that would catch it. It
never edits product code. A defect it finds becomes a report with a failing test, not a
patch. It pairs with the read-only reviewer in `experts/<name>/` and hands its PR to
DottiusMaximus. It never queues or merges.

| Tester | Target | Reviewer it pairs with | Status |
|---|---|---|---|
| [pythrust](pythrust/) | baileyrd/PythRust | [experts/pythrust](../experts/pythrust/) | unmeasured |

Each directory holds `prompt.md` (Claude subagent), `codex.md` (Codex, with `<TASK>` and
`<OWNER/REPOSITORY>` filled in by the dispatcher), `tester.toml` (target paths) and
`interview.md` (the five words, the tester profiles and the pick). `orchestrator check`
reads `expert.toml` only, so a tester is not covered by it: leak-check the prompts by
hand against the reviewer's `bench/cases/<name>/` keys.

## Measuring a tester (not built yet)

A test counts when it **fails on the buggy SHA and passes on the fix** (D17). The
developer fix bench (`bench/fixcases/`, [developers/README.md](../developers/README.md))
already pins a fix commit at its parent and holds the fix's tests back. A tester needs the
inverse grade:

- **Case**: a past fix commit, as for a developer; the task names the area and the defect
  class but never the symptom, and the fix and its test files stay hidden.
- **Run**: Eval-Kit starts a fresh checkout of the buggy parent, with Edit and Write
  limited to test paths, the reviewer's sandbox otherwise.
- **Grade** (executed): the run's test files are applied to the buggy parent, which must
  fail them for a test-side reason (not a build error or timeout), then to the fix, which
  must pass them. **recall** = cases with a red-then-green test; **precision** = share of
  the run's tests that pass on the fix (a test red on the fix is wrong or a real bug,
  triaged by hand); **strength** = share that also fail on a plausible wrong fix, by hand.
- **Dev set**: the reviewer's PRs 47, 48 and 65 and issues #70-#73 are held out of the
  prompt. Use fixes from other review commits (`python3 -m orchestrator mine`), and keep
  at least three, so "measured" (D27) holds. Report dev-set recall with the caveat that a
  class named in the prompt tests applying a class, not discovering one.

Until that grader exists, the tester is unmeasured and must not be activated or synced.
No bench ran for this tester. The grader and the runs are queued work for baileyAi
(D24); see the PR body for the paste-ready prompt.
