"""Route a change to its reviewers: which experts' `paths` match the changed files.

Pure: takes manifests and file names, returns expert names. `paths` is a top-level list of
globs in expert.toml (`*` stays inside a directory, `**` crosses them). An expert with
`fallback = true` covers the files nobody else claims in its target repo.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Route:
    """What routing needs from an expert.toml."""

    name: str
    repo: str
    paths: tuple[str, ...]
    fallback: bool


def routes(manifests: list[dict]) -> list[Route]:
    """Read each manifest's repo (from its prompts), `paths` and `fallback`; refuse bad ones."""
    return [_route(m) for m in manifests]


def reviewers(table: list[Route], repo: str, files: list[str]) -> list[str]:
    """Names of every expert in `repo` whose paths match a file, plus the fallback if some
    file matched nobody. Sorted, so the output is stable. Raises on a repo with no expert."""
    here = [r for r in table if r.repo.lower() == repo.lower()]
    if not here:
        raise ValueError(f"no expert targets {repo}; known: {', '.join(sorted({r.repo for r in table}))}")
    hit: set[str] = set()
    uncovered = False
    for f in files:
        matched = {r.name for r in here if any(_regex(p).fullmatch(f) for p in r.paths)}
        hit |= matched
        uncovered |= not matched
    if uncovered:
        hit |= {r.name for r in here if r.fallback}
    return sorted(hit)


def _route(m: dict) -> Route:
    name = m.get("name")
    repos = {p["target_repo"] for p in m.get("prompt", [])}
    paths = m.get("paths", [])
    if len(repos) != 1:
        raise ValueError(f"{name}: prompts must share one target_repo, found {sorted(repos)}")
    if not isinstance(paths, list) or not all(isinstance(p, str) and p for p in paths):
        raise ValueError(f"{name}: paths must be a list of non-empty globs")
    fallback = m.get("fallback", False)
    if not paths and not fallback:
        raise ValueError(f"{name}: needs `paths`, or `fallback = true`")
    return Route(name, repos.pop(), tuple(paths), bool(fallback))


@lru_cache(maxsize=None)
def _regex(glob: str) -> re.Pattern[str]:
    """`**/` matches zero or more directories, `**` anything, `*` and `?` stay in a directory."""
    out, i = [], 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif glob.startswith("**", i):
            out.append(".*")
            i += 2
        else:
            c = glob[i]
            out.append("[^/]*" if c == "*" else "[^/]" if c == "?" else re.escape(c))
            i += 1
    return re.compile("".join(out))
