import tempfile
import unittest
from pathlib import Path

from bench import scoreboard
from bench.__main__ import ROOT, main
from bench.scorer.model import BenchError

SUMMARY = 'report = "r.md"\nstatus = "archive"\ncases = 1\nruns = 5\nrecall = 0.5\nprecision = 1.0\n'


def tree(prs: list[int], summary: str | None, report: bool = True) -> Path:
    root = Path(tempfile.mkdtemp())
    (root / "experts" / "x").mkdir(parents=True)
    (root / "experts" / "x" / "expert.toml").write_text("")
    for i, pr in enumerate(prs):
        d = root / "bench" / "cases" / "x" / f"{pr}-r{i}"
        d.mkdir(parents=True)
        (d / "pr.toml").write_text(f'repo = "o/r"\npr = {pr}\n')
    (root / "reports" / "x").mkdir(parents=True)
    if summary is not None:
        (root / "reports" / "x" / "summary.toml").write_text(summary)
    if report:
        (root / "reports" / "x" / "r.md").write_text("")
    return root


class ScoreboardTest(unittest.TestCase):
    def test_happy_path(self) -> None:
        out = scoreboard.render(tree([1, 2, 3], SUMMARY))
        self.assertIn("| x | 3 | 1/3 | 5 | 0.50 | 1.00 | yes | archive |  | [r.md](x/r.md) |", out)

    def test_no_report(self) -> None:
        out = scoreboard.render(tree([1], None))
        self.assertIn("| x | 1 | 0/1 | — | — | — | no | no report |", out)

    def test_fewer_than_three_prs_counts_distinct(self) -> None:
        out = scoreboard.render(tree([1, 1, 2], SUMMARY))
        self.assertIn("| x | 2 | 1/3 |", out)
        self.assertIn("| no | archive |", out)

    def test_caveats_rendered(self) -> None:
        out = scoreboard.render(tree([1, 2, 3], SUMMARY + 'caveats = ["a", "b"]\n'))
        self.assertIn("| a; b |", out)

    def test_missing_report_file_fails(self) -> None:
        with self.assertRaises(BenchError):
            scoreboard.render(tree([1], SUMMARY, report=False))

    def test_missing_field_and_range_fail(self) -> None:
        with self.assertRaises(BenchError):
            scoreboard.render(tree([1], 'report = "r.md"\n'))
        with self.assertRaises(BenchError):
            scoreboard.render(tree([1], SUMMARY.replace("0.5", "1.5")))

    def test_check_detects_drift(self) -> None:
        root = tree([1], SUMMARY)
        self.assertFalse(scoreboard.write(root, check=True))
        scoreboard.write(root)
        self.assertTrue(scoreboard.write(root, check=True))

    def test_committed_scoreboard_is_current(self) -> None:
        self.assertEqual(main(["scoreboard", "--check"]), 0)


if __name__ == "__main__":
    unittest.main()
