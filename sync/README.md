# Sync

Prompts are versioned here; target repos only receive copies. Each `[[prompt]]` in an
expert's `expert.toml` names its `target_repo` and `target_path`.

To publish a promoted prompt, copy the file to its target path in a PR on the target
repo, under that repo's contribution rules, citing this repo's commit and the bench
report that justified the promotion. A copy is never edited in the target repo; a
change there comes back here as a variant and goes through the bench.

Each Claude subagent prompt runs `guard/readonly.py` before every Bash call (its
frontmatter `hooks`). Sync that file with the prompts to
`.claude/hooks/expert-readonly-guard.py` in the target repo; a prompt synced without it
fails every Bash call, which is the safe direction.

## The script

    python3 -m sync <expert> --target <checkout> [--developer] [--allow-caveat] [--check]

Copies the expert's `prompt.md` and `codex.md` to their `target_path`s and `guard/readonly.py`
to `.claude/hooks/expert-readonly-guard.py`, then prints the PR body (commit, report link,
recall/precision, "a copy is never edited here"). `--developer` syncs `developers/<name>` and
its paired reviewer together. It refuses an expert with no graded report, one whose report
carries caveats unless `--allow-caveat` (named in the PR body), and files with uncommitted
changes. `--check` copies nothing and exits 1 on drift. It never runs git in the target:
a person or agent branches, commits and opens the PR there under that repo's rules.
