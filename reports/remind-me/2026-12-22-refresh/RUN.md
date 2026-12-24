# remind-me, 2026-12-22, refresh run (5 cases, 25 runs, not graded)

Prompt: `experts/remind-me/` at this repo's `099603bf` (`prompt_sha`, branch
`claude/project-thread-f886ur`), refreshed since the 2026-10-31 baseline's `9ebbf172`:
`git diff 9ebbf172 HEAD -- experts/remind-me` is 4 files, +167 −81 (grounding for ADR-0032
and ADR-0033, the retired store copy/parity dropped; routing paths). Reviewer model
`claude-opus-5-5`, judge `claude-sonnet-5-5`, Claude Code **2.1.358**, Eval-Kit `1c42e23`
(main; the baseline used `75521eb` and 2.1.314), 5 runs per case, one fresh checkout per run.
rusty-remind-me clone at `d79f67cd9` when the setup checks ran; all case SHAs present.

Not graded: the per-run files `*.toml` in this folder are the unfilled skeletons from
`bench extract`. Only the judge's per-key pass counts are reported, and they are first-pass
numbers, not recall.

## Judge per-key hit rates against the 2026-10-31 baseline

| Case | Key | Baseline judge | This run |
|---|---|---|---|
| 343-r1 | K1 overlapping prefixed-token matches panic in `replace()` | 5/5 | 5/5 |
| 343-r1 | K2 a card number next to other digits escapes redaction | 5/5 | **5/5** |
| 343-r2 | K1 a later word-adjacent digit group cancels card redaction | 5/5 | 5/5 |
| 344-r1 | K1 sync outbox carries the new evidence but the old weight | 5/5 | 4/5 |
| 346-r1 | K1 a malformed index falls back to array position | 5/5 | 4/5 |
| 346-r1 | K2 chunked embeddings responses are not decoded | 5/5 | 2/5 |
| 346-r2 | K1 `dechunk` accepts a body truncated after the zero-size chunk | 0/5 | **5/5** |
| **Total** | | **30/35** | **30/35** |

Same total, different split: the one key the baseline missed outright (346-r2 K1) is now
caught in all five runs, and 346-r1 K2 (credited in the baseline for any mention, including
under validation gaps) fell from 5/5 to 2/5, with small drops on 344-r1 K1 and 346-r1 K1.
Overall judge pass rate 84% of runs. Five runs per key, so a 4/5 against a 5/5 is within noise.
`by-check.txt` is the raw `evalkit score --by-check` output.

**343-r1 K2** (a card number next to other digits escapes redaction): the judge passed it in
all 5 runs, as in the baseline.

## Executed defects filed as optional

Yes, by the report text (first read; not graded): in `## Optional improvements` sections,
runs state that they executed or probed these.

- 343-r2 run 2: two different tokens written with no separator; the second token's prefix is
  preceded by a letter or digit, so the anchor filter skips it, and `ghp_<40>github_pat_<82>`
  leaves `_pat_bbbb…` behind (executed). This leaves part of a secret unredacted.
- 343-r1 runs 2 and 5: test.pypi.org tokens (`pypi-AgENdGVzdC5weXBpLm9yZw…`) are not
  redacted (executed, stored as-is); run 5 also found newer GitLab prefixes (`glptt-` executed).
- 346-r2 run 2: a leading `+` in a chunk size is accepted (executed); a non-2xx reply with a
  broken chunked body loses the status code (executed).
- 346-r2 run 4: `Content-Length` is never checked on non-chunked bodies (probe: `Content-Length:
  999` with a complete body returned `Ok`).

Whether each is a real defect, a gap the key does not cover or an accepted limit is not graded.

## Wall time, tokens and cost

- Eval-Kit run: 25/25 ok, 0 failed, **3 h 07 min** wall (11,203 s) at `--jobs 4`. The baseline
  took 26 min 44 s wall, so this run was about 7× slower per run.
- Summed run time 701 min (baseline 92 min): 343-r1 103 m, 343-r2 139 m, 344-r1 159 m,
  346-r1 142 m, 346-r2 159 m; the longest single run was 2,839 s.
- Reviewer runs: **45.1M tokens, $34.21** (from each report's header; judge calls, about 35,
  are not included). The baseline's reviewer runs were 26.1M tokens and $25.38.
- The runs run `cargo` in the sandbox against the target; I did not check why they were
  slower, only that the run was making progress throughout (store records and active
  `claude -p` processes).

## Setup and smoke test

- Fresh clone at `099603bf` on `claude/project-thread-f886ur` (a descendant of `20cc74b`).
  Its PR #47 was open. Fresh Eval-Kit store; Eval-Kit main already at `1c42e23`.
- Checks: `python3 -m unittest` 154 tests OK; `orchestrator check experts/remind-me` 0 problems
  (5 cases); `bench suite remind-me --check` passes; `evalkit score` on the fresh store was
  empty. `cargo fetch` on the target exits 0 but prints template `Cargo.toml` warnings from a
  git dependency checkout.
- **Smoke test** (a temp project with the suite's `[settings]`): reading
  `$EXPERT_AGENTS/README.md` was denied (Read deny rule and sandbox) and `curl
  https://github.com` failed with a 403 (`blocked-by-allowlist`). **No network domains
  allowed.**
- **Free disk:** 533G on `~` and 16G on `/tmp` before; 485G at its lowest during the run (the
  runs' builds); 533G on `~` after the run.

## Odd runs and late-notice turns

- **One run had a turn after the answer:** 344-r1 run 2 (`turns = 2`). Eval-Kit scores its
  first turn's answer, which is what the report holds. `evalkit score` says so: "1 run(s) had a
  turn after the answer, such as a reply to a notice". The other 24 runs are `turns = 1`.
- Run times vary widely inside a case (343-r1: 446 s to 2,271 s).
- That run's first-turn report records 111 test failures it attributed to the sandbox
  (read-only `$HOME`, socket rules) in code the diff does not touch; that is what the report
  says, not something I checked.

## Caveat: isolation

The generated suite does not set Eval-Kit's `isolated` option (`isolated=false` in
`keys.txt`) and I did not edit it. The sandbox settings still deny `$EXPERT_AGENTS`, `$TARGET`
and `~/.claude` to the run.

## Not available to me

The job file `bench-queue/jobs/remind-me-refresh-20261222.md` was not readable on this
machine (`/mnt/project-files` is absent), so I followed the coordinator's summary of it.
