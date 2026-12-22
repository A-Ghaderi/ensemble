"""No file Ensemble ships hides text: no direction overrides, zero-width or control characters in source,
pages or docs ("Trojan Source"). Ruff checks Python; this checks everything else too. Tests that need such
characters write them as escapes."""

from __future__ import annotations

import subprocess
import unicodedata
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SUFFIXES = {".py", ".js", ".json", ".md", ".html", ".css", ".toml", ".yaml", ".yml", ".sh", ".svg", ".rb"}


def _files() -> list[Path]:
    listed = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True, check=False
    )
    if listed.returncode != 0:
        pytest.skip("not a git checkout")
    return [ROOT / f for f in listed.stdout.split() if Path(f).suffix in SUFFIXES and (ROOT / f).is_file()]


def test_no_hidden_characters_in_shipped_files():
    found = []
    for path in _files():
        text = path.read_text(encoding="utf-8", errors="replace")
        for n, line in enumerate(text.splitlines(), 1):
            bad = {f"U+{ord(c):04X}" for c in line if c != "\t" and unicodedata.category(c) in ("Cc", "Cf")}
            if bad:
                found.append(f"{path.relative_to(ROOT)}:{n}: {', '.join(sorted(bad))}")
    assert not found, "\n".join(found[:20])
