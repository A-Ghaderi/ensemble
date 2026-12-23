from __future__ import annotations

import os

import pytest

from ensemble.paths import (
    any_symbol_overlap,
    build_output,
    find_repo_root,
    is_glob,
    literal_prefix,
    matches,
    normalize_path,
    normalize_pattern,
    patterns_overlap,
    symbols_overlap,
)

# ------------------------------------------------------------------ normalize_path


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("src/app/models.py", "src/app/models.py"),
        ("./src/app/models.py", "src/app/models.py"),
        ("././src/x.py", "src/x.py"),
        ("/src/x.py", "src/x.py"),
        ("src//app///x.py", "src/app/x.py"),
        ("src/./app/x.py", "src/app/x.py"),
        ("src/app/../lib/x.py", "src/lib/x.py"),
        ("src\\app\\models.py", "src/app/models.py"),
        ("  src/x.py  ", "src/x.py"),
        ("src/app/", "src/app"),
        ("", ""),
        (".", ""),
        # leading '..' cannot escape the root: it is dropped
        ("../x.py", "x.py"),
        ("a/../../b.py", "b.py"),
    ],
)
def test_normalize_path(raw, expected):
    assert normalize_path(raw) == expected


@pytest.mark.parametrize(
    ("raw", "root", "expected"),
    [
        ("/repo/src/x.py", "/repo", "src/x.py"),
        ("/repo/src/x.py", "/repo/", "src/x.py"),
        ("/repo", "/repo", ""),
        ("C:\\work\\repo\\src\\x.py", "C:\\work\\repo", "src/x.py"),
        ("src/x.py", "/repo", "src/x.py"),  # already relative
        # a sibling directory sharing the prefix is not inside the root
        ("/repository/x.py", "/repo", "repository/x.py"),
    ],
)
def test_normalize_path_root_stripping(raw, root, expected):
    assert normalize_path(raw, root) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("src/billing/", "src/billing/**"),
        ("src\\billing\\", "src/billing/**"),
        ("src/billing/**/", "src/billing/**"),
        ("./src/*.py", "src/*.py"),
        ("", "**"),
        ("/", "**"),
        ("src/billing", "src/billing"),
    ],
)
def test_normalize_pattern(raw, expected):
    assert normalize_pattern(raw) == expected


def test_is_glob_and_literal_prefix():
    assert is_glob("src/*.py")
    assert is_glob("a?b")
    assert is_glob("x[ab]")
    assert not is_glob("src/a.py")
    assert literal_prefix("src/billing/**") == "src/billing"
    assert literal_prefix("src/**/*.sql") == "src"
    assert literal_prefix("*.py") == ""
    assert literal_prefix("src/a.py") == "src/a.py"


# ------------------------------------------------------------------ matches


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        ("src/app/models.py", "src/app/models.py", True),
        ("src/app/models.py", "./src/app/models.py", True),
        ("src/app/models.py", "src/app/models.pyc", False),
        # '**' crosses directories
        ("src/billing/**", "src/billing/money.py", True),
        ("src/billing/**", "src/billing/sub/deep/x.py", True),
        ("src/billing/**", "src/billingx/money.py", False),
        ("src/billing/**", "src/other/money.py", False),
        ("**", "anything/at/all.txt", True),
        # '**/' matches zero or more directories
        ("src/**/*.sql", "src/a.sql", True),
        ("src/**/*.sql", "src/db/migrations/001.sql", True),
        ("src/**/*.sql", "src/db/x.py", False),
        ("**/*.py", "x.py", True),
        ("**/*.py", "a/b/c.py", True),
        # '*' does not cross directories
        ("src/*.py", "src/a.py", True),
        ("src/*.py", "src/sub/a.py", False),
        ("*.md", "README.md", True),
        ("*.md", "docs/README.md", False),
        # '?' is one non-slash char
        ("src/a?.py", "src/ab.py", True),
        ("src/a?.py", "src/abc.py", False),
        ("src/a?.py", "src/a/.py", False),
        # character classes, incl. negation
        ("src/[ab].py", "src/a.py", True),
        ("src/[ab].py", "src/c.py", False),
        ("src/[!ab].py", "src/c.py", True),
        ("src/[!ab].py", "src/a.py", False),
        ("src/[a-c]x.py", "src/bx.py", True),
        # unclosed bracket is literal
        ("src/[x.py", "src/[x.py", True),
        # regex metacharacters are literal
        ("src/a+b.py", "src/a+b.py", True),
        ("src/a.py", "src/aXpy", False),
        # plain directory pattern covers files beneath it
        ("src/billing", "src/billing/money.py", True),
        ("src/billing", "src/billing.py", False),
        # trailing slash shorthand
        ("src/billing/", "src/billing/money.py", True),
        ("src/billing/", "src/billing.py", False),
        # backslash paths
        ("src/billing/**", "src\\billing\\money.py", True),
    ],
)
def test_matches(pattern, path, expected):
    assert matches(pattern, path) is expected


# ------------------------------------------------------------------ patterns_overlap


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("src/a.py", "src/a.py", True),
        ("src/a.py", "./src/a.py", True),
        ("src/a.py", "src/b.py", False),
        ("src/billing/**", "src/billing/money.py", True),
        ("src/billing/money.py", "src/billing/**", True),
        ("src/billing/", "src/billing/money.py", True),
        ("src/billing", "src/billing/*.py", True),
        ("src/**", "src/billing/**", True),
        ("src/billing/**", "src/**/*.sql", True),
        ("**/*.py", "src/models.py", True),
        ("src/a/**", "src/b/**", False),  # disjoint dirs
        ("src/a/*.py", "lib/a/*.py", False),
        ("src/**/*.py", "src/**/*.ts", False),  # disjoint extension constraints
        ("src/**/*.py", "src/**/*.py", True),
        ("src/*.py", "src/**", True),
        ("src/a.py", "src/*.ts", False),
        ("src/**/*.py", "**", True),
    ],
)
def test_patterns_overlap(a, b, expected):
    assert patterns_overlap(a, b) is expected
    assert patterns_overlap(b, a) is expected  # symmetric


def test_patterns_overlap_compound_extension():
    # src/billing/x.test.ts matches both
    assert patterns_overlap("src/**/*.test.ts", "src/billing/*.ts")


# ------------------------------------------------------------------ symbols


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("Invoice", "Invoice", True),
        ("Invoice", "Invoice.total", True),
        ("Invoice.total", "Invoice", True),
        ("Invoice.total", "Invoice.tax", False),
        ("Invoice", "InvoiceLine", False),  # prefix but not a container
        ("Invoice.total", "Invoice.totals", False),
        (None, "x", True),
        ("x", None, True),
        ("", "x", True),
    ],
)
def test_symbols_overlap(a, b, expected):
    assert symbols_overlap(a, b) is expected


def test_any_symbol_overlap_tristate():
    assert any_symbol_overlap([], ["a"]) is None
    assert any_symbol_overlap(None, None) is None
    assert any_symbol_overlap(["a", "B.c"], ["B"]) is True
    assert any_symbol_overlap(["a"], ["b"]) is False


def test_find_repo_root(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    deep = repo / "src" / "pkg"
    deep.mkdir(parents=True)
    assert find_repo_root(str(deep)) == str(repo)
    # .ensemble/config.json wins over an outer .git
    sub = repo / "sub"
    (sub / ".ensemble").mkdir(parents=True)
    (sub / ".ensemble" / "config.json").write_text("{}")
    (sub / "x").mkdir()
    assert find_repo_root(str(sub / "x")) == str(sub)
    lone = tmp_path / "lone"
    lone.mkdir()
    assert find_repo_root(str(lone)) in (None,) or os.path.exists(os.path.join(find_repo_root(str(lone)), ".git"))


@pytest.mark.parametrize(
    ("path", "built"),
    [
        ("shop/__pycache__/cart.cpython-313.pyc", True),
        ("node_modules/left-pad/index.js", True),
        ("app/.pytest_cache/v/cache/nodeids", True),
        ("Main.class", True),
        (".DS_Store", True),
        ("shop/cart.py", False),
        ("docs/pycache.md", False),
        ("src/node_modules.py", False),
    ],
)
def test_build_output(path, built):
    assert build_output(path) is built
