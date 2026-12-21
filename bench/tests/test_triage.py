import tempfile
import unittest
from collections import Counter
from pathlib import Path

from bench import triage
from bench.scorer.model import BenchError

RUN = '''case = "x/1-r1"
variant = "baseline"
prompt_sha = "a"
run = 1

[[finding]]
id = "F1"
severity = "P1"
title = "caught"
match = "K1"
quality = "caught"

[[finding]]
id = "F2"
title = "bad | pipe"
triage = "false_positive"
reason = "trace wrong"

[[finding]]
id = "F3"
title = "design"
triage = "design_question"
reason = "documented"

[[finding]]
id = "F4"
title = "real"
triage = "real"
reason = "ran it"
'''


class TriageTest(unittest.TestCase):
    def _expert(self, text: str = RUN) -> Path:
        tmp = Path(tempfile.mkdtemp())
        d = tmp / "x" / "2026-01-01-baseline"
        d.mkdir(parents=True)
        (d / "1-r1-1.toml").write_text(text)
        return tmp / "x"

    def test_precision_excludes_design_questions(self) -> None:
        out = triage.render("x", triage.load_rows(self._expert()), 0.5)
        self.assertIn("**0.667** (2 true, 1 false positive, 1 design excluded)", out)
        self.assertIn("bad \\| pipe", out)

    def test_unverdicted_finding_is_refused(self) -> None:
        d = self._expert(RUN + '\n[[finding]]\nid = "F5"\ntitle = "t"\n')
        with self.assertRaises(BenchError):
            triage.load_rows(d)

    def test_precision_none_when_no_findings(self) -> None:
        self.assertIsNone(triage.precision(Counter()))
