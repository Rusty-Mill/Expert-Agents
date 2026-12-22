"""Review ledger: an append-only JSONL file, one line per state change of a dispatch.

Local and untracked (D1223): rows hold findings that may quote private target code. A dispatch
is keyed by repo, PR, head SHA and reviewer; its current state is its latest row. Dottius fills
`triage` later (real / design / false positive) by editing a row's line or appending a copy.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

STATES = ("dispatched", "completed", "failed", "stale")
Key = tuple[str, int, str, str]


@dataclass(frozen=True)
class Row:
    repo: str
    pr: int
    head: str
    base: str
    reviewer: str
    engine: str
    model: str
    attempt: int
    state: str
    at: str
    verdict: str = ""
    findings: str = ""
    triage: dict[str, str] = field(default_factory=dict)

    @property
    def key(self) -> Key:
        return (self.repo.lower(), self.pr, self.head, self.reviewer)


def default_path(env: dict[str, str] | None = None) -> Path:
    """--ledger beats $EXPERT_AGENTS_LEDGER beats ~/.expert-agents/ledger.jsonl."""
    env = os.environ if env is None else env
    return Path(env.get("EXPERT_AGENTS_LEDGER") or Path.home() / ".expert-agents" / "ledger.jsonl")


def load(path: Path) -> list[Row]:
    if not path.is_file():
        return []
    rows = []
    for n, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            rows.append(Row(**json.loads(line)))
        except (ValueError, TypeError) as err:
            raise ValueError(f"{path}:{n}: bad ledger row: {err}") from err
    return rows


def append(path: Path, row: Row) -> None:
    if row.state not in STATES:
        raise ValueError(f"unknown state {row.state!r}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(asdict(row), sort_keys=True) + "\n")


def current(rows: list[Row], key: Key) -> Row | None:
    """The latest row for a key, or None."""
    return next((r for r in reversed(rows) if r.key == key), None)


def attempts(rows: list[Row], key: Key) -> int:
    return sum(1 for r in rows if r.key == key and r.state == "dispatched")


def blocks_dispatch(rows: list[Row], key: Key) -> Row | None:
    """The row that forbids a new dispatch: the key is dispatched or completed. A failed or
    stale key may be retried (a new attempt)."""
    row = current(rows, key)
    return row if row and row.state in ("dispatched", "completed") else None


def prior_findings(rows: list[Row], repo: str, pr: int, reviewer: str, head: str) -> str:
    """Findings of the latest completed review of this PR and reviewer at an earlier head."""
    for r in reversed(rows):
        if (r.repo.lower(), r.pr, r.reviewer) == (repo.lower(), pr, reviewer) \
                and r.head != head and r.state == "completed" and r.findings:
            return f"Review of head {r.head}:\n\n{r.findings}"
    return ""
