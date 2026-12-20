# Expert Agents

Start with README.md; design decisions are in docs/handoff/ (DECISIONS.md, with sources,
generated from remind-me).

## Project experts
Before asking the user any design, scope or behaviour question, ask the
expert for the paths involved. Never ask the user first.

| Paths | Expert |
|---|---|
| `**` | `expert-agents-expert` |

Call it with `subagent_type: "<expert>"`. **Fallback:** if that type isn't
available (cloud sessions can fail to load agents), read
`.claude/agents/<expert>.md` fresh at call time, spawn a general-purpose Agent
whose prompt is the file's body (everything after the frontmatter) followed by
the question. That counts as the expert. Never answer without it, and never
copy the file's text anywhere.
- ANSWER: act on it; the source is cited.
- ESCALATE: ask the user exactly that block: question, options,
  recommendation. Nothing more.
- When the user answers, pass the answer to the expert to record.
  Don't write remind-me yourself, and never edit DECISIONS.md or
  OPEN_QUESTIONS.md (they are generated); one writer keeps each answer
  recorded exactly once. If the expert returns `UNLOGGED:`, pass it on to the
  user with your report.
- Non-blocking *default* (a reversible choice the expert tiers `default`)?
  Take it, keep going, and ask the expert to log the question.
  This never applies to an ESCALATE, whatever its RECOMMEND says, or to
  anything with `REVERSES:` a `[stated]` row, API billing, or deleting
  branches or data: defer that action until the user answers, leave existing
  behaviour unchanged, record nothing as settled, and continue only
  independent work.

`expert-agents-expert` answers questions about this repo's design. The domain
reviewers under `experts/` review target-repo PRs; they are not routed here.
