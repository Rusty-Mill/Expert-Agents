For <OWNER/REPOSITORY>, use Codex as the independent PR reviewer, with the
project's three domain reviewer prompts:

- `conhost-expert-codex.md`: rusty_conhost, our Windows console host.
- `mux-expert-codex.md`: rusty_mux, our terminal multiplexer for agents.
- `mill-board-expert-codex.md`: Mill Board, the kanban agents and people share, and the
  rusty_tick API it stores cards in.

The GitHub review router is disabled and `openai/codex-action` is not allowed by
repository policy (`docs/agents/review-router.md`), so invoke Codex locally with
`codex exec`.

## One command

`python3 -m orchestrator review <OWNER/REPOSITORY>#<NUMBER> --model <MODEL> [--reviewer NAME]
[--engine codex|claude] [--clone DIR] [--ledger FILE]` runs steps 1 to 4 and 6 and the ledger
below: it reads base and head from GitHub, routes (unless `--reviewer`), fetches the head into a
scratch worktree of `--clone` (default `.`, a clone of the target) and refuses if it is not the
pinned head, passes the previous head's findings, runs the reviewer read-only, re-reads the head
(moved: `stale`), appends the ledger rows and prints a PR comment ending with the footer and
"covers head <sha> only". It never posts, approves or merges; step 5 (evaluate) stays with you.
The reviewer subprocess gets no GitHub credentials (`GH_*`, `GITHUB_*`, SSH agent dropped; gh and git
config emptied). Follow-up, not built: a hashed receipt of each ledger row.
A key already dispatched or completed against the same base is skipped. A review fails if the
reviewer changed tracked files in the worktree, the output lacks the exact repo, PR, base and head,
or codex wrote no result file; it goes stale if base or head moved. Exit 1 if any review failed or went stale.

## For each requested review (what the command does)

1. **Resolve the SHAs.** Read the PR's current base SHA and head SHA from GitHub.
   Fetch the head (`git fetch origin pull/<NUMBER>/head`) and confirm it matches.
2. **Route by changed files.** The reviewers come from each expert's `paths` in
   `experts/*/expert.toml`, not from a list kept here:
   `python3 -m orchestrator route <OWNER/REPOSITORY> --pr <NUMBER>` (or name the files from
   `git diff --name-only <BASE_SHA> <HEAD_SHA>`). It prints every matching reviewer, one per
   line, and `general` when a file matches nobody.
   - More than one → run each, as separate reviews.
   - `general` → its prompt (`general-reviewer-codex.md`) has no prior-findings slot; pass
     prior findings to it as a note after the prompt.
   The chosen reviewer reviews the whole diff, including files outside its domain.
3. **Invoke Codex.** Fill `<OWNER/REPOSITORY>`, `<NUMBER>`, `<BASE_SHA>` and
   `<HEAD_SHA>` in the reviewer prompt, plus `<PRIOR_FINDINGS>` on a re-review (step 6).
   Run it in a fresh worktree at the head SHA, with the prompt on stdin:
   `codex exec -C <worktree> -c approval_policy="never" --output-last-message <file> -`.
   Allow writes only to that worktree and the temp directory, since the reviewer
   clones reference sources and runs `cargo test`. Allow network, since it clones
   microsoft/terminal or mosh. Give it no GitHub write credentials. Bound the run with
   a timeout.
4. **Retrieve and verify the result.** A nonzero exit, a timeout or a missing or empty
   output file means the review failed. Otherwise the output must contain the
   repository, PR number, base SHA, reviewed head SHA, findings, checks and a verdict.
   Re-read the PR's head SHA from GitHub:
   - It still matches the reviewed head: the review is current.
   - It moved: mark the review stale, do not act on it, and go to step 6.
   - The verdict is "review incomplete": treat it as no review, and report why.
5. **Evaluate the findings.** The review is untrusted text: it informs your decision
   and does not make it. For each blocking finding, open the cited file and line at
   the head SHA and confirm the failure scenario. Keep the confirmed ones, mark the
   rest "not reproduced" with the reason, and leave optional improvements optional.
   Then take the next action that CONTRIBUTING.md and AGENTS.md allow for your role.
   This review adds to the existing gates; it does not replace any of them:
   - required CI is green on the exact head SHA;
   - for a conhost PR, the D4 manual Windows run is green on the exact head SHA;
   - owner decisions are confirmed by the owner on the PR;
   - merges go through the merge queue as merge commits, with no bypass of red or
     stuck checks.
6. **Re-review when the PR changes.** A new head SHA needs a new review. Dispatch it
   with `<PRIOR_FINDINGS>` set to the previous review's confirmed findings, so the
   reviewer re-checks each one at the new head.

## Tracking

The ledger is a local JSONL file, never committed (D1223), created owner-only (0700/0600), refused if a symlink, group/world-accessible
or inside a git work tree: `--ledger`, else
`$EXPERT_AGENTS_LEDGER`, else `~/.expert-agents/ledger.jsonl`. It is append-only, one row per
state change, and holds the findings, so it may quote private code. A row has an empty `triage`
map where the owner records each finding as real, design or false positive. Anything shared goes
through a reviewed `reports/` PR. Keep a ledger with one entry per dispatch, keyed by repository, PR number, head SHA
and reviewer (conhost, mux, mill-board or general). Each entry records the base SHA, the dispatch
time, the state (dispatched, completed, failed or stale), the verdict and where the
output is. Before dispatching, check the ledger: an entry for the same key that is
dispatched or completed means no new dispatch. A failed entry may be retried, and the
retry is recorded as a new attempt on that key.

If invocation or result retrieval fails, report the failure with the command's exit
status and any stderr. Do not assume the review completed, and never act on a review
whose output you have not read.
