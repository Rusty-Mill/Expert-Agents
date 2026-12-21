"""Routing changed files to reviewers."""

import contextlib
import io
import unittest
from pathlib import Path
from unittest import mock

import orchestrator.__main__ as cli
from orchestrator import route
from orchestrator.route import Route

REPO = "o/mill"
TABLE = [
    Route("mux", REPO, ("crates/mux/**", "docs/mux/*.md"), False),
    Route("deps", REPO, ("**/Cargo.toml", "Cargo.lock"), False),
    Route("general", REPO, (), True),
    Route("solo", "o/solo", ("src/**",), False),
]


class ReviewersTest(unittest.TestCase):
    def test_one_match(self) -> None:
        self.assertEqual(route.reviewers(TABLE, REPO, ["crates/mux/src/a.rs"]), ["mux"])

    def test_a_file_can_match_several_reviewers(self) -> None:
        got = route.reviewers(TABLE, REPO, ["crates/mux/Cargo.toml"])
        self.assertEqual(got, ["deps", "mux"])

    def test_a_root_file_matches_double_star_slash(self) -> None:
        self.assertEqual(route.reviewers(TABLE, REPO, ["Cargo.toml"]), ["deps"])

    def test_uncovered_file_adds_the_fallback_even_beside_a_match(self) -> None:
        got = route.reviewers(TABLE, REPO, ["crates/mux/a.rs", "README.md"])
        self.assertEqual(got, ["general", "mux"])

    def test_no_fallback_when_every_file_is_covered(self) -> None:
        self.assertNotIn("general", route.reviewers(TABLE, REPO, ["crates/mux/a.rs"]))

    def test_repo_without_a_fallback_may_return_nobody(self) -> None:
        self.assertEqual(route.reviewers(TABLE, "o/solo", ["docs/x.md"]), [])

    def test_unknown_repo_is_refused_and_names_the_known_ones(self) -> None:
        with self.assertRaisesRegex(ValueError, "no expert targets x/y; known: o/mill, o/solo"):
            route.reviewers(TABLE, "x/y", ["a"])

    def test_repo_names_ignore_case(self) -> None:
        self.assertEqual(route.reviewers(TABLE, "O/Solo", ["src/a"]), ["solo"])

    def test_single_star_stays_in_its_directory(self) -> None:
        self.assertEqual(route.reviewers(TABLE, REPO, ["docs/mux/sub/a.md"]), ["general"])

    def test_no_files_routes_nobody(self) -> None:
        self.assertEqual(route.reviewers(TABLE, REPO, []), [])


class RoutesTest(unittest.TestCase):
    def manifest(self, **extra: object) -> dict:
        return {"name": "x", "prompt": [{"target_repo": "o/r"}, {"target_repo": "o/r"}], **extra}

    def test_paths_and_fallback_are_read(self) -> None:
        got = route.routes([self.manifest(paths=["a/**"]), self.manifest(fallback=True)])
        self.assertEqual([(r.paths, r.fallback) for r in got], [(("a/**",), False), ((), True)])

    def test_an_expert_with_neither_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "x: needs `paths`"):
            route.routes([self.manifest()])

    def test_bad_paths_are_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "non-empty globs"):
            route.routes([self.manifest(paths=[""])])

    def test_two_target_repos_are_refused(self) -> None:
        m = {"name": "x", "paths": ["a"], "prompt": [{"target_repo": "o/a"}, {"target_repo": "o/b"}]}
        with self.assertRaisesRegex(ValueError, "one target_repo"):
            route.routes([m])


class CliTest(unittest.TestCase):
    def run_cli(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(["route", *argv])
        return code, out.getvalue()

    def test_the_real_experts_route_a_mux_and_a_cargo_change(self) -> None:
        code, out = self.run_cli("Rusty-Mill/rusty_mill", "crates/apps/rusty_mux/src/lib.rs", "docs/x.md")
        self.assertEqual((code, out.split()), (0, ["general", "mux"]))

    def test_unknown_repo_fails(self) -> None:
        self.assertEqual(self.run_cli("nobody/nothing", "a")[0], 1)

    def test_files_xor_pr(self) -> None:
        self.assertEqual(self.run_cli("Rusty-Mill/rusty_mill")[0], 1)
        self.assertEqual(self.run_cli("Rusty-Mill/rusty_mill", "a", "--pr", "1")[0], 1)

    def test_pr_pages_through_gh(self) -> None:
        page1 = "[" + ",".join('{"filename": "f%d"}' % i for i in range(100)) + "]"
        runs = [mock.Mock(returncode=0, stdout=page1), mock.Mock(returncode=0, stdout='[{"filename": "last"}]')]
        with mock.patch("subprocess.run", side_effect=runs) as run:
            files = cli.pr_files("o/r", 7)
        self.assertEqual((len(files), files[-1], run.call_count), (101, "last", 2))
        self.assertIn("pulls/7/files?per_page=100&page=2", run.call_args.args[0][2])

    def test_gh_failure_is_reported(self) -> None:
        bad = mock.Mock(returncode=1, stdout="", stderr="HTTP 404")
        with mock.patch("subprocess.run", return_value=bad), self.assertRaisesRegex(ValueError, "HTTP 404"):
            cli.pr_files("o/r", 7)


class RepoManifestsTest(unittest.TestCase):
    def test_every_expert_routes_and_general_is_the_only_fallback(self) -> None:
        import tomllib
        root = Path(__file__).resolve().parents[2] / "experts"
        manifests = [tomllib.loads((d / "expert.toml").read_text()) for d in sorted(root.iterdir()) if d.is_dir()]
        table = route.routes(manifests)
        self.assertEqual([r.name for r in table if r.fallback], ["general"])


if __name__ == "__main__":
    unittest.main()
