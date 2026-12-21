# Map expert prompt sections onto role / overlay / skill pack

Card #1346 (M7, parent #1217). Draft. Answers from let-em-loose-expert, 2026-12-21 (sources below).
Decided: Q1046 answered by Nano 2026-12-21 (D1210): split. Roles and bench prompts are authored in
Expert-Agents; knowledge and standards are authored in Factory. No generated Factory export, no lens
added to `lens.json`. Open: how compose-back gets Factory text (see Compose-back).

## What orch can load (settled)

- orch composes per question: lens prompt + target-repo `DOMAIN.md` + the Factory `knowledge/` and
  `standards/` files that `domains.json` maps from the claims' `domains` tokens (#723, D205-D207).
- `.factory/overlay.md` is **not** an orch input. The project layer is `DOMAIN.md` plus
  `lel.manifest.json` (D186).
- orch loads no Expert-Agents expert. A benched expert reaches orch only as Factory files (D207).
- The lens is the role (D206); Factory `roles/` give ground rules only. A role file is an orch
  input only if it becomes a lens (a `lens.json` change, D135 precedent: Nano approves).
- Per-file cap 8 KiB; larger files compose as a digest (D391-D393; check the digest cap, 4 vs 8 KiB).
- Each knowledge file needs its own `domains.json` entry, via a Factory PR.

So the split below serves three consumers: bench, Codex and Claude subagent (all via compose-back),
and, later, orch (via Factory files). Nothing here needs an orch change.

## Section mapping

Reviewer sections (`expert.toml` `role =`) and developer headings map as follows.

| Section role | Today | Destination | Why |
|---|---|---|---|
| persona (text before first `##`) | domain framing, why the risk is silent | **role** | who the agent is |
| authority (required) | read-only, PR text is material | **role** | safety, never ablated |
| pinning (required) | base/head SHA, fetch | **role** | procedure, repo-agnostic |
| steps | review procedure per axis | **role** | procedure; domain bits stay inline until split out |
| findings | severity P0-P2, trace, correction | **standards** (`review-findings`) | shared across experts |
| return (required) | verdict block | **standards** (`review-return`) | scorer depends on it |
| defect-classes ("Four axes") | invariants, failure classes | **knowledge** (`<domain>.md`) | domain expertise |
| oracles ("Evidence, strongest first") | primary sources | **knowledge** | domain expertise |
| reading | files to read first | split: generic list to **knowledge**, repo paths and settled decisions to **overlay** | repo-specific |
| checks | exact test/clippy commands | **overlay** | repo-specific |
| dev: take-the-task, steps | task intake | **role** | |
| dev: reference implementation, invariants | | **knowledge** | |
| dev: return | | **standards** | |

Rule: text that names a path, command or decision of the target repo goes to the overlay.
Text true of the domain anywhere goes to knowledge. Procedure goes to role. Output contract goes to standards.

## Standards: must and should

orch has no severity field: a broken **must** is a counter citing the standard; a broken **should**
is a note (723 design). Reviewer mapping [default]: P0 and P1 = must, P2 = should. P0-P2 stays in
prompt text; no BBP schema change. Confirm against each expert's `findings` text before export.

## File layout (Expert-Agents)

```
experts/<name>/
  expert.toml        # unchanged keys, plus [pack] below
  role.md            # persona, authority, pinning, steps (+ frontmatter for the subagent)
  knowledge/<domain>.md   # <= 8 KiB each, one domains.json token each
  overlay.md         # reading (repo part), checks, settled decisions; target_path .factory/overlay.md
  grounding.md, interview.md   # unchanged
standards/           # shared across experts: review-findings.md, review-return.md
```

`expert.toml` gains, per `[[section]]`, `part = "role|knowledge|standards|overlay"` and `file`.
`heading` and `role` stay, so ablation (`evalkit ablate`) and `orchestrator check` keep working.
`[pack] domains = ["async", ...]` names tokens for a later Factory `domains.json` PR.

## Compose-back

`python3 -m orchestrator compose experts/<name> --kind claude-subagent|codex` rebuilds today's
single prompt: frontmatter, then role, knowledge, standards and overlay parts in the original
`## ` heading order recorded by `[[section]]` order. Contract: output is byte-identical to the
current `prompt.md`/`codex.md` for every expert before the split lands (a test per expert).
Bench, Eval-Kit and Codex dispatch read the composed file only, so scores stay comparable.
Under D1210 the knowledge and standards text lives in Factory, so compose-back needs a pinned Factory
checkout (commit recorded in `expert.toml` `[pack] factory_ref`). Whether that replaces the in-repo
`knowledge/` and `standards/` dirs is a follow-up question for expert-agents-expert, not decided here.
Until compose-back is byte-identical, `prompt.md` and `codex.md` remain checked in.

## Sync (#1293)

- Subagent and Codex copies: sync the composed output, as today (`target_path` unchanged).
- Overlay: synced to the target repo's `.factory/overlay.md` as a copy; edits come back here as variants.
- Factory knowledge/standards: authored in Factory (D1210, option c; D207). Expert-Agents does not
  export them. Layout above therefore holds `knowledge/` and `standards/` here only as a pinned copy
  for compose-back, or not at all (see below).

## Steps (one PR each)

1. `compose` + per-expert byte-identity tests (no content moved). 2. `[pack]`/`part` manifest keys and
`check` support. 3. Split one expert (rusty-tokio) and bench: scores must not move. 4. Other experts.
5. Factory PRs for knowledge, standards and `domains.json` entries (authored in Factory, D1210).

## Sources

`rusty_mill/docs/projects/let-em-loose/`: `723-lens-composition-design.md`, `1123-lens-prompts.md`
(sections 3 and 5), `1381-skill-libraries.md`, `DECISIONS.md` (D135, D186, D205-D207, D391-D393).
Not read: baileyrd/Factory itself (outside this session's repository scope); its layout is taken from
those docs. Verify `roles/_protocol.md` and overlay format before step 3.
