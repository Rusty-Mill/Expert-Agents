"""Tests for `python3 -m sync` against a throwaway Expert-Agents tree."""

import contextlib
import io
import subprocess
import tempfile
import unittest
from pathlib import Path

from sync.__main__ import main

TOML = """name = "x"
version = 1
{extra}
[[prompt]]
file = "prompt.md"
kind = "claude-subagent"
target_repo = "o/target"
target_path = ".claude/agents/x.md"

[[prompt]]
file = "codex.md"
kind = "codex"
target_repo = "o/target"
target_path = "docs/x-codex.md"
"""


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def make_tree(root: Path, caveats: str = "[]", report: bool = True) -> None:
    write(root / "experts/x/expert.toml", TOML.format(extra=""))
    write(root / "experts/x/prompt.md", "prompt\n")
    write(root / "experts/x/codex.md", "codex\n")
    write(root / "developers/x/developer.toml", TOML.format(extra='kind = "developer"\nreviewer = "experts/x"').replace("agents/x.md", "agents/dev.md").replace("x-codex", "dev-codex"))
    write(root / "developers/x/prompt.md", "dev\n")
    write(root / "developers/x/codex.md", "devcodex\n")
    write(root / "guard/readonly.py", "guard\n")
    if report:
        write(root / "reports/x/summary.toml", f'report = "r.md"\ncases = 2\nruns = 10\nrecall = 0.5\nprecision = 1.0\ncaveats = {caveats}\n')
        write(root / "reports/x/r.md", "report\n")
    for cmd in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "c"]):
        subprocess.run(["git", "-C", str(root), *cmd], check=True)


def run(root: Path, *argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv), root)
    return code, out.getvalue(), err.getvalue()


class SyncTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "ea"
        self.target = Path(self._tmp.name) / "target"
        self.target.mkdir()

    def test_happy_path_copies_and_prints_pr_body(self) -> None:
        make_tree(self.root)
        code, out, _ = run(self.root, "x", "--target", str(self.target))
        self.assertEqual(code, 0)
        self.assertEqual((self.target / ".claude/agents/x.md").read_text(), "prompt\n")
        self.assertEqual((self.target / "docs/x-codex.md").read_text(), "codex\n")
        self.assertEqual((self.target / ".claude/hooks/expert-readonly-guard.py").read_text(), "guard\n")
        self.assertIn("Recall 0.5, precision 1.0", out)
        self.assertIn("reports/x/r.md", out)
        self.assertIn("never edited here", out)

    def test_developer_syncs_with_paired_reviewer(self) -> None:
        make_tree(self.root)
        self.assertEqual(run(self.root, "x", "--target", str(self.target), "--developer")[0], 0)
        self.assertEqual((self.target / ".claude/agents/dev.md").read_text(), "dev\n")
        self.assertEqual((self.target / ".claude/agents/x.md").read_text(), "prompt\n")

    def test_missing_report_refused_and_nothing_copied(self) -> None:
        make_tree(self.root, report=False)
        code, _, err = run(self.root, "x", "--target", str(self.target))
        self.assertEqual(code, 1)
        self.assertIn("no graded report", err)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_caveat_refused_unless_allowed_and_then_named(self) -> None:
        make_tree(self.root, caveats='["author-run"]')
        code, _, err = run(self.root, "x", "--target", str(self.target))
        self.assertEqual(code, 1)
        self.assertIn("author-run", err)
        code, out, _ = run(self.root, "x", "--target", str(self.target), "--allow-caveat")
        self.assertEqual(code, 0)
        self.assertIn("--allow-caveat", out)
        self.assertIn("- author-run", out)

    def test_uncommitted_prompt_refused(self) -> None:
        make_tree(self.root)
        (self.root / "experts/x/prompt.md").write_text("edited\n")
        code, _, err = run(self.root, "x", "--target", str(self.target))
        self.assertEqual(code, 1)
        self.assertIn("uncommitted", err)

    def test_check_detects_drift_and_missing_then_clean(self) -> None:
        make_tree(self.root)
        code, out, _ = run(self.root, "x", "--target", str(self.target), "--check")
        self.assertEqual(code, 1)
        self.assertIn("missing: .claude/agents/x.md", out)
        run(self.root, "x", "--target", str(self.target))
        self.assertEqual(run(self.root, "x", "--target", str(self.target), "--check")[0], 0)
        (self.target / "docs/x-codex.md").write_text("tampered\n")
        code, out, _ = run(self.root, "x", "--target", str(self.target), "--check")
        self.assertEqual(code, 1)
        self.assertIn("differs: docs/x-codex.md", out)

    def test_unknown_expert_and_bad_target(self) -> None:
        make_tree(self.root)
        code, _, err = run(self.root, "nope", "--target", str(self.target))
        self.assertEqual(code, 1)
        self.assertIn("unknown expert", err)
        code, _, err = run(self.root, "x", "--target", str(self.target / "absent"))
        self.assertEqual(code, 1)
        self.assertIn("not a directory", err)

    def test_repo_experts_all_plan(self) -> None:
        from sync.__main__ import ROOT, plan

        for d in sorted((ROOT / "experts").iterdir()):
            if (d / "expert.toml").is_file() and d.name != "general":
                plan(ROOT, d.name, developer=(ROOT / "developers" / d.name).is_dir())


if __name__ == "__main__":
    unittest.main()
