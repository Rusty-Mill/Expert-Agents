"""Review dispatch: head pinning, re-review, ledger keying, missing reviewer."""

import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import orchestrator.__main__ as cli
from orchestrator import ledger, review

HEAD, BASE, MOVED = "a" * 40, "b" * 40, "c" * 40
OUT = f"o/r PR 7 base {BASE} head {HEAD}\nFindings: none\nVerdict: **no blocking findings**\n"


def cp(out: str = "", code: int = 0, err: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], code, out, err)


class Fake:
    """Stands in for git, gh and the engine; records every call and the engine's stdin."""

    def __init__(self, fetched: str = HEAD, live: str = HEAD, text: str = OUT, code: int = 0) -> None:
        self.fetched, self.live, self.text, self.code = fetched, live, text, code
        self.calls: list[list[str]] = []
        self.stdin: list[str] = []

    def __call__(self, args: list[str], **kw) -> subprocess.CompletedProcess:
        self.calls.append(args)
        if args[0] == "gh":
            return cp(json.dumps({"base": {"sha": BASE}, "head": {"sha": self.live}}))
        if "rev-parse" in args:
            return cp(self.fetched + "\n")
        if args[0] in ("codex", "claude"):
            self.stdin.append(kw["input"])
            if args[0] == "codex":
                Path(args[args.index("--output-last-message") + 1]).write_text(self.text)
            return cp(self.text, self.code, "boom" if self.code else "")
        return cp()


def job(**kw) -> review.Job:
    base = dict(repo="o/r", pr=7, base=BASE, head=HEAD, reviewer="mux", engine="codex",
                model="m", clone=Path("."), prompt="PR <NUMBER> <HEAD_SHA> <PRIOR_FINDINGS>")
    return review.Job(**{**base, **kw})


class DispatchTest(unittest.TestCase):
    def setUp(self) -> None:
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name) / "l.jsonl"

    def test_completed_row_is_keyed_and_logged(self) -> None:
        row = review.dispatch(job(), self.path, Fake())
        self.assertEqual((row.state, row.verdict), ("completed", "no blocking findings"))
        states = [r.state for r in ledger.load(self.path)]
        self.assertEqual(states, ["dispatched", "completed"])
        self.assertEqual(row.key, ("o/r", 7, HEAD, "mux"))
        self.assertEqual(row.triage, {})

    def test_head_pinning_refuses_a_moved_pr(self) -> None:
        run = Fake(fetched=MOVED)
        row = review.dispatch(job(), self.path, run)
        self.assertEqual(row.state, "failed")
        self.assertIn("pinned head", row.findings)
        self.assertFalse(any(c[0] == "codex" for c in run.calls))

    def test_head_moving_during_review_marks_stale(self) -> None:
        row = review.dispatch(job(), self.path, Fake(live=MOVED))
        self.assertEqual(row.state, "stale")
        self.assertIn("Do not act", review.comment(row))

    def test_same_key_is_not_dispatched_twice(self) -> None:
        review.dispatch(job(), self.path, Fake())
        run = Fake()
        self.assertIsNone(review.dispatch(job(), self.path, run))
        self.assertEqual(run.calls, [])

    def test_other_reviewer_or_head_is_a_new_key(self) -> None:
        review.dispatch(job(), self.path, Fake())
        self.assertIsNotNone(review.dispatch(job(reviewer="conhost"), self.path, Fake()))

    def test_failed_key_retries_as_a_new_attempt(self) -> None:
        review.dispatch(job(), self.path, Fake(code=1, text=""))
        row = review.dispatch(job(), self.path, Fake())
        self.assertEqual((row.state, row.attempt), ("completed", 2))

    def test_output_without_the_head_is_review_incomplete(self) -> None:
        row = review.dispatch(job(), self.path, Fake(text="Verdict: **no blocking findings**"))
        self.assertEqual(row.state, "failed")

    def test_rereview_passes_prior_findings(self) -> None:
        review.dispatch(job(), self.path, Fake(text=OUT + "P1 lost wakeup\n"))
        head2 = "d" * 40
        run = Fake(fetched=head2, live=head2, text=OUT.replace(HEAD, head2))
        review.dispatch(job(head=head2), self.path, run)
        self.assertIn("P1 lost wakeup", run.stdin[0])
        self.assertIn(HEAD, run.stdin[0])

    def test_first_review_says_so(self) -> None:
        run = Fake()
        review.dispatch(job(), self.path, run)
        self.assertIn("first review", run.stdin[0])

    def test_prompt_without_a_slot_gets_a_note(self) -> None:
        out = review.fill("no slot <HEAD_SHA>", job(), "old")
        self.assertIn("old", out)

    def test_claude_engine_is_read_only_and_needs_a_model_flag(self) -> None:
        cmd = review.command(job(engine="claude"), Path("t"), Path("o"))
        self.assertEqual(cmd[cmd.index("--model") + 1], "m")
        self.assertIn("Write", cmd)

    def test_comment_states_head_scope_and_footer(self) -> None:
        text = review.comment(review.dispatch(job(), self.path, Fake()))
        self.assertIn(f"covers head `{HEAD}` only", text)
        self.assertTrue(text.rstrip().endswith("Claude Code](https://claude.ai/code)_"))

    def test_parse_target(self) -> None:
        self.assertEqual(review.parse_target("o/r#7"), ("o/r", 7))
        with self.assertRaises(ValueError):
            review.parse_target("o/r/7")


class CliTest(unittest.TestCase):
    def test_missing_reviewer_is_an_error(self) -> None:
        err = io.StringIO()
        with mock.patch.object(review, "pr_shas", return_value=(BASE, HEAD)), \
                contextlib.redirect_stderr(err):
            code = cli.main(["review", "o/r#7", "--model", "m", "--reviewer", "nope"])
        self.assertEqual(code, 1)
        self.assertIn("no reviewer 'nope'", err.getvalue())

    def test_model_is_required(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.main(["review", "o/r#7"])


class LedgerTest(unittest.TestCase):
    def test_env_path(self) -> None:
        self.assertEqual(ledger.default_path({"EXPERT_AGENTS_LEDGER": "/x/l"}), Path("/x/l"))

    def test_bad_row_names_its_line(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "l"
            p.write_text("{}\n")
            with self.assertRaisesRegex(ValueError, ":1:"):
                ledger.load(p)


if __name__ == "__main__":
    unittest.main()
