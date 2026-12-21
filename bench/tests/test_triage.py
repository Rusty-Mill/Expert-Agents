from pathlib import Path

import pytest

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


def _expert(tmp_path: Path, text: str = RUN) -> Path:
    d = tmp_path / "x" / "2026-01-01-baseline"
    d.mkdir(parents=True)
    (d / "1-r1-1.toml").write_text(text)
    return tmp_path / "x"


def test_precision_excludes_design_questions(tmp_path: Path) -> None:
    rows = triage.load_rows(_expert(tmp_path))
    out = triage.render("x", rows, 0.5)
    assert "**0.667** (2 true, 1 false positive, 1 design excluded)" in out
    assert "bad \\| pipe" in out


def test_unverdicted_finding_is_refused(tmp_path: Path) -> None:
    d = _expert(tmp_path, RUN + '\n[[finding]]\nid = "F5"\ntitle = "t"\n')
    with pytest.raises(BenchError):
        triage.load_rows(d)


def test_precision_none_when_no_findings() -> None:
    assert triage.precision(triage.Counter()) is None
