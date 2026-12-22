"""The labelled code-intelligence corpus (scripts/eval_codeintel.py) must stay perfect, and the masking
that makes the TypeScript, Go and Java readers reliable is checked directly."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from ensemble.codeintel.cfamily import mask

ROOT = Path(__file__).resolve().parents[2]


def test_every_label_in_the_corpus_is_met():
    run = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "eval_codeintel.py"), "--show", "--require", "1.0"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    assert run.returncode == 0, run.stdout + run.stderr
    assert "Misses" not in run.stdout


def test_braces_in_comments_and_literals_never_count():
    ts = "a = \"{\"; b = `x ${ {k: 1}.k } {`; c = /\\{+/g; // {\n/* { */ d = '}';"
    structure, text = mask(ts, "ts")
    assert structure.count("{") == structure.count("}") == 0
    assert len(structure) == len(ts)
    assert structure.count("\n") == 1
    assert '"{"' in text
    assert "//" not in text
    java = 'String t = """\n  { not code\n  """;\nchar c = \'{\';'
    assert "{" not in mask(java, "java")[0]
    go = "s := `{{.X}}`\nr := '{'"
    assert "{" not in mask(go, "go")[0]


def test_a_division_is_not_a_regex():
    structure, _ = mask("x = a / b; y = { z: c / d }", "ts")
    assert structure.count("{") == structure.count("}") == 1
