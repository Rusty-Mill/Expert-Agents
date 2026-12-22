"""Review ledger: an append-only JSONL file, one line per state change of a dispatch.

Local and untracked (D1223): rows hold findings that may quote private target code. A dispatch
is keyed by repo, PR, head SHA and reviewer; its current state is its latest row. Dottius fills
`triage` later (real / design / false positive) by editing a row's line or appending a copy.
"""

from __future__ import annotations

import json
import os
import stat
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


def safe_path(path: Path) -> Path:
    """Refuse a ledger inside a git work tree (own or via a symlinked ancestor): findings may
    quote private code and must never become commit-eligible."""
    real = Path(os.path.realpath(path))
    for d in real.parents:
        if (d / ".git").exists():
            raise ValueError(f"ledger {path} resolves into the git work tree {d}; choose a path outside it")
    return real


def append(path: Path, row: Row) -> None:
    """Append one row through an fd opened owner-only, no symlink follow; the file must be a
    regular file of ours with no group or other access."""
    if row.state not in STATES:
        raise ValueError(f"unknown state {row.state!r}")
    real = safe_path(path)
    real.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError(f"ledger {path} must be a regular file owned by you with mode 0600 "
                             f"(is {stat.filemode(st.st_mode)}); fix with chmod 600")
        f.write(json.dumps(asdict(row), sort_keys=True) + "\n")


def current(rows: list[Row], key: Key) -> Row | None:
    """The latest row for a key, or None."""
    return next((r for r in reversed(rows) if r.key == key), None)


def attempts(rows: list[Row], key: Key) -> int:
    return sum(1 for r in rows if r.key == key and r.state == "dispatched")


def blocks_dispatch(rows: list[Row], key: Key, base: str) -> Row | None:
    """The row that forbids a new dispatch: the key is dispatched or completed against this
    same base. A failed or stale key, or one reviewed against another base, may be re-run."""
    row = current(rows, key)
    return row if row and row.state in ("dispatched", "completed") and row.base == base else None


def prior_findings(rows: list[Row], repo: str, pr: int, reviewer: str, head: str) -> str:
    """Findings of the latest completed review of this PR and reviewer at an earlier head."""
    for r in reversed(rows):
        if (r.repo.lower(), r.pr, r.reviewer) == (repo.lower(), pr, reviewer) \
                and r.head != head and r.state == "completed" and r.findings:
            return f"Review of head {r.head}:\n\n{r.findings}"
    return ""
