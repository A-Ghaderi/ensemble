"""Which files a shell command's text shows it would write (checked before it runs)."""

from __future__ import annotations

import pytest

from ensemble.integrations.claude_code.shell import shell_write_targets


@pytest.mark.parametrize(
    ("command", "targets"),
    [
        ("sed -i 's/a/b/' shop/pricing.py", ["shop/pricing.py"]),
        ("sed -i.bak -e 's/a/b/' -e 's/c/d/' shop/a.py shop/b.py", ["shop/a.py", "shop/b.py"]),
        ("perl -pi -e 's/x/y/' lib/money.rb", ["lib/money.rb"]),
        ("FOO=1 sed -i 's/x/y/' a.py", ["a.py"]),
        ("cat > shop/new.py <<'EOF'\ndef f() -> int:\n    return 1 if a > b else 2\nEOF", ["shop/new.py"]),
        ("cat >> tests/test_cart.py <<'EOF'\n\ndef test_x():\n    assert 1 > 0\nEOF", ["tests/test_cart.py"]),
        ("echo hi >> notes.txt && pytest -q 2>&1 | tee out.log", ["notes.txt", "out.log"]),
        ("git log --oneline | head -3 2>err.txt", ["err.txt"]),
        ("cp shop/a.py shop/b.py", ["shop/b.py"]),
        ("mv -f old.py new.py", ["new.py"]),
        ("python3 -c \"s=open('shop/p.py').read(); open('shop/p.py','w').write(s)\"", ["shop/p.py"]),
        ("python -c \"from pathlib import Path; Path('shop/y.py').write_text('x')\"", ["shop/y.py"]),
    ],
)
def test_files_it_writes(command, targets):
    assert shell_write_targets(command) == targets


@pytest.mark.parametrize(
    "command",
    [
        "pytest -q > /dev/null 2>&1",
        "git status; ls -la",
        "grep -n foo shop/*.py",
        "echo $X > $OUT",
        "for f in a b; do echo $f > out/$f; done",
        "python -c 'print(1 > 2)'",
        "sed 's/a/b/' shop/pricing.py",  # prints, edits nothing
        "cat shop/pricing.py | wc -l",
        "echo 'unclosed > quote",
    ],
)
def test_commands_that_write_no_named_file(command):
    assert shell_write_targets(command) == []
