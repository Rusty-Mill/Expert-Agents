# Expert Agents (stub)

Expert PR reviewers live under `experts/<name>/` (`interview.md`, `grounding.md`, `prompt.md`,
`codex.md`, `expert.toml`). Tools: `python3 -m orchestrator new|mine|codex|check`,
`python3 -m bench suite|extract|prepare`, `python3 -m evalkit` (Eval-Kit, separate repo).
Bench cases: `bench/cases/<name>/`. Reports: `reports/<name>/`. Tests: `python3 -m unittest`
(refuses uncommitted changes under `experts/`). Reviews go to `dottiusmaximus`; agents never merge.
