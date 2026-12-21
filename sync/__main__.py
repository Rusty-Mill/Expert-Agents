"""Publish a promoted prompt to its target repo.

  python3 -m sync <expert> --target <checkout> [--developer] [--allow-caveat] [--check]

Copies the expert's prompts (and guard/readonly.py) to the paths its manifest names and
prints the PR body. With --developer, syncs developers/<name> and its paired reviewer
together. --check copies nothing and exits 1 on drift. It never touches git in the target.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO_URL = "https://github.com/Rusty-Mill/Expert-Agents"
GUARD = (Path("guard/readonly.py"), ".claude/hooks/expert-readonly-guard.py")


class SyncError(Exception):
    """A refusal the user can act on."""


@dataclass(frozen=True)
class Copy:
    src: Path  # relative to the Expert-Agents root
    dest: str  # relative to the target checkout


@dataclass(frozen=True)
class Plan:
    expert: str
    repo: str
    copies: tuple[Copy, ...]


def load_toml(path: Path) -> dict:
    if not path.is_file():
        raise SyncError(f"missing {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}")
    with path.open("rb") as f:
        return tomllib.load(f)


def prompt_copies(folder: Path, manifest: dict) -> list[tuple[Copy, str]]:
    return [(Copy(folder / p["file"], p["target_path"]), p["target_repo"]) for p in manifest["prompt"]]


def plan(root: Path, name: str, developer: bool) -> Plan:
    """Work out what to copy where; the reviewer's guard always goes with it."""
    expert_dir = root / "experts" / name
    if not (expert_dir / "expert.toml").is_file():
        raise SyncError(f"unknown expert {name!r}: no experts/{name}/expert.toml")
    items = prompt_copies(expert_dir.relative_to(root), load_toml(expert_dir / "expert.toml"))
    if developer:
        dev_dir = root / "developers" / name
        dev = load_toml(dev_dir / "developer.toml")
        if dev.get("reviewer") != f"experts/{name}":
            raise SyncError(f"developers/{name} is paired with {dev.get('reviewer')!r}, not experts/{name}")
        items += prompt_copies(dev_dir.relative_to(root), dev)
    repos = {repo for _, repo in items}
    if len(repos) != 1:
        raise SyncError(f"{name} targets more than one repo: {sorted(repos)}")
    copies = tuple(c for c, _ in items) + (Copy(*GUARD),)
    return Plan(name, repos.pop(), copies)


def gate(root: Path, name: str, allow_caveat: bool) -> dict:
    """Return the expert's report summary, or refuse it."""
    summary = load_toml(root / "reports" / name / "summary.toml") if (root / "reports" / name).is_dir() else None
    if summary is None or "report" not in summary:
        raise SyncError(f"{name} has no graded report (reports/{name}/summary.toml)")
    if not (root / "reports" / name / summary["report"]).is_file():
        raise SyncError(f"reports/{name}/{summary['report']} is named but missing")
    if "recall" not in summary or "precision" not in summary:
        raise SyncError(f"reports/{name}/summary.toml has no recall/precision")
    if summary.get("caveats") and not allow_caveat:
        listed = "; ".join(summary["caveats"])
        raise SyncError(f"{name}'s report carries caveats ({listed}); pass --allow-caveat to publish anyway")
    return summary


def git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if done.returncode != 0:
        raise SyncError(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def commit_of(root: Path, copies: tuple[Copy, ...]) -> str:
    """HEAD, refusing when a file to publish differs from it (the PR would cite the wrong text)."""
    paths = [str(c.src) for c in copies]
    if git(root, "status", "--porcelain", "--", *paths):
        raise SyncError("files to publish have uncommitted changes; commit them first")
    return git(root, "rev-parse", "HEAD")


def drift(root: Path, target: Path, copies: tuple[Copy, ...]) -> list[str]:
    """One line per target file that is missing or differs."""
    out = []
    for c in copies:
        dest = target / c.dest
        if not dest.is_file():
            out.append(f"missing: {c.dest}")
        elif dest.read_bytes() != (root / c.src).read_bytes():
            out.append(f"differs: {c.dest}")
    return out


def pr_body(p: Plan, commit: str, summary: dict, allow_caveat: bool) -> str:
    link = f"{REPO_URL}/blob/{commit}/reports/{p.expert}/{summary['report']}"
    lines = [
        f"Sync the `{p.expert}` prompts from Expert-Agents commit `{commit}`.",
        "",
        f"- Report: {link}",
        f"- Recall {summary['recall']}, precision {summary['precision']} ({summary.get('cases', '?')} cases, {summary.get('runs', '?')} runs)",
        "- Files: " + ", ".join(f"`{c.dest}`" for c in p.copies),
    ]
    if allow_caveat and summary.get("caveats"):
        lines += ["", "Published with `--allow-caveat`; the report carries:"]
        lines += [f"- {c}" for c in summary["caveats"]]
    lines += ["", "A copy is never edited here; changes go back to Expert-Agents."]
    return "\n".join(lines)


def run(root: Path, args: argparse.Namespace) -> int:
    target: Path = args.target
    if not target.is_dir():
        raise SyncError(f"target {target} is not a directory")
    p = plan(root, args.expert, args.developer)
    if args.check:
        found = drift(root, target, p.copies)
        print("\n".join(found) if found else "in sync")
        return 1 if found else 0
    summary = gate(root, args.expert, args.allow_caveat)
    commit = commit_of(root, p.copies)
    for c in p.copies:
        dest = target / c.dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes((root / c.src).read_bytes())
    print(pr_body(p, commit, summary, args.allow_caveat))
    return 0


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="sync", description=__doc__.splitlines()[0])
    ap.add_argument("expert")
    ap.add_argument("--target", type=Path, required=True, help="checkout of the target repo")
    ap.add_argument("--developer", action="store_true", help="sync the developer and its paired reviewer")
    ap.add_argument("--allow-caveat", action="store_true", help="publish despite report caveats (named in the PR body)")
    ap.add_argument("--check", action="store_true", help="report drift; copy nothing; exit 1 on drift")
    return ap


def main(argv: list[str], root: Path = ROOT) -> int:
    try:
        return run(root, parser().parse_args(argv))
    except (SyncError, OSError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
