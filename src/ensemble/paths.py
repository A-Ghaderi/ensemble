"""Repository paths, glob patterns and symbol names: the coordinates of all work (stdlib only).

Everything Ensemble stores is addressed by repo-relative POSIX paths, so two contributors' checkouts
in different directories (or on different OSes) agree on what "the same file" means.

Patterns are repo-relative POSIX globs:
  * ``src/app/models.py``   – a single file
  * ``src/billing/**``      – a directory tree
  * ``src/**/*.sql``        – ``**`` crosses directories, ``*`` does not
  * ``src/billing/``        – trailing slash is shorthand for ``src/billing/**``
"""

from __future__ import annotations

import os
import posixpath
import re
from collections.abc import Sequence
from functools import lru_cache

REPO_CONFIG_DIR = ".ensemble"
REPO_CONFIG_FILE = "config.json"

_GLOB_CHARS = set("*?[")


BUILD_DIRS = frozenset(
    {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".nox", ".venv", "node_modules", ".gradle"}
)
"""Folders of caches and installed packages: never anyone's work, even in a repository with no ``.gitignore``."""
BUILD_SUFFIXES = (".pyc", ".pyo", ".class", ".o", ".obj")
BUILD_FILES = frozenset({".DS_Store", "Thumbs.db"})


def build_output(path: str) -> bool:
    """Whether *path* (repo-relative) is a cache, compiled file or installed package rather than source:
    a test run in a repository without a ``.gitignore`` would otherwise count as editing them."""
    parts = path.replace("\\", "/").split("/")
    return (
        any(part in BUILD_DIRS for part in parts[:-1]) or parts[-1] in BUILD_FILES or parts[-1].endswith(BUILD_SUFFIXES)
    )


def normalize_path(path: str, root: str | None = None) -> str:
    """Return a clean repo-relative POSIX path (no leading ``./`` or ``/``)."""
    p = path.replace("\\", "/").strip()
    if root:
        r = root.replace("\\", "/").rstrip("/")
        if p == r:
            return ""
        if p.startswith(r + "/"):
            p = p[len(r) + 1 :]
    while p.startswith("./"):
        p = p[2:]
    p = p.lstrip("/")
    parts: list[str] = []
    for part in p.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
            continue
        parts.append(part)
    return "/".join(parts)


def normalize_pattern(pattern: str) -> str:
    raw = pattern.replace("\\", "/").strip()
    trailing = raw.endswith("/")
    p = normalize_path(raw)
    if not p:
        return "**"
    if trailing and not p.endswith("**"):
        p = p + "/**"
    return p


def is_glob(pattern: str) -> bool:
    return any(c in _GLOB_CHARS for c in pattern)


@lru_cache(maxsize=4096)
def _compile(pattern: str) -> re.Pattern[str]:
    out = []
    i = 0
    n = len(pattern)
    while i < n:
        c = pattern[i]
        if c == "*":
            if i + 1 < n and pattern[i + 1] == "*":
                # '**/' matches zero or more directories; trailing '**' matches everything.
                if i + 2 < n and pattern[i + 2] == "/":
                    out.append("(?:.*/)?")
                    i += 3
                    continue
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "[":
            j = pattern.find("]", i + 1)
            if j == -1:
                out.append(re.escape(c))
            else:
                body = pattern[i + 1 : j].replace("\\", "\\\\")
                if body.startswith("!"):
                    body = "^" + body[1:]
                out.append(f"[{body}]")
                i = j
        else:
            out.append(re.escape(c))
        i += 1
    return re.compile("^" + "".join(out) + "$")


def matches(pattern: str, path: str) -> bool:
    pattern = normalize_pattern(pattern)
    path = normalize_path(path)
    if pattern == path:
        return True
    if _compile(pattern).match(path):
        return True
    # A plain directory pattern ("src/billing") covers files beneath it.
    return not is_glob(pattern) and path.startswith(pattern + "/")


def literal_prefix(pattern: str) -> str:
    """The directory portion of a pattern before the first glob character."""
    pattern = normalize_pattern(pattern)
    parts = []
    for part in pattern.split("/"):
        if is_glob(part):
            break
        parts.append(part)
    return "/".join(parts)


def patterns_overlap(a: str, b: str) -> bool:
    """Conservative test of whether two globs can match a common path."""
    a, b = normalize_pattern(a), normalize_pattern(b)
    if a == b:
        return True
    if matches(a, b) or matches(b, a):
        return True
    pa, pb = literal_prefix(a), literal_prefix(b)
    a_glob, b_glob = is_glob(a), is_glob(b)
    if a_glob and b_glob:
        # Both are globs: overlapping when one literal prefix contains the other and the
        # extension constraints (if any) agree.
        if not (pa == pb or pa.startswith(pb + "/") or pb.startswith(pa + "/") or not pa or not pb):
            return False
        ea, eb = _ext_constraint(a), _ext_constraint(b)
        return ea is None or eb is None or ea.endswith(eb) or eb.endswith(ea)
    return False


def _ext_constraint(pattern: str) -> str | None:
    last = pattern.rsplit("/", 1)[-1]
    m = re.fullmatch(r"\*(\.[A-Za-z0-9_.]+)", last)
    return m.group(1) if m else None


def symbols_overlap(a: str | None, b: str | None) -> bool:
    """Symbols overlap if either is unknown, they are equal, or one contains the other
    (``Invoice`` contains ``Invoice.total``)."""
    if not a or not b:
        return True
    return a == b or a.startswith(b + ".") or b.startswith(a + ".")


def any_symbol_overlap(a: Sequence[str] | None, b: Sequence[str] | None) -> bool | None:
    """Tri-state: None when either side has no symbol information."""
    if not a or not b:
        return None
    return any(symbols_overlap(x, y) for x in a for y in b)


def find_repo_root(start: str) -> str | None:
    """Walk up from *start* looking for ``.ensemble/config.json`` then ``.git``."""
    cur = os.path.abspath(start)
    git_root = None
    while True:
        if os.path.isfile(os.path.join(cur, REPO_CONFIG_DIR, REPO_CONFIG_FILE)):
            return cur
        if git_root is None and os.path.exists(os.path.join(cur, ".git")):
            git_root = cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return git_root
        cur = parent


_TEST_DIRS = frozenset({"test", "tests", "__tests__", "spec", "specs"})
_TEST_FILE = re.compile(
    r"^(?:test_.+\.py|.+_test\.(?:py|rb|go)|.+_spec\.rb|.+\.(?:test|spec)\.[jt]sx?|.+Tests?\.(?:java|kt))$"
)


def is_test_file(path: str) -> bool:
    """Whether *path* looks like a test (a ``tests/`` folder, ``test_x.py``, ``x_test.go``, ``x.spec.ts``...):
    nothing outside the tests imports what it defines."""
    parts = normalize_path(path).split("/")
    return bool(_TEST_FILE.match(parts[-1])) or any(part in _TEST_DIRS for part in parts[:-1])


def suffix(path: str) -> str:
    """Lower-cased file extension including the dot (``".py"``), or ``""``."""
    name = posixpath.basename(path)
    return posixpath.splitext(name)[1].lower() if not name.startswith(".") or name.count(".") > 1 else ""


def repo_relative(file_path: str, root: str, cwd: str | None = None) -> str | None:
    """Strictly resolve *file_path* to a repo-relative path.

    Returns ``None`` when the path is outside *root* or inside ``.git``. Symlinked roots are handled
    (e.g. macOS ``/tmp`` vs ``/private/tmp``). Relative paths are taken relative to *cwd* (or *root*).
    """
    if not file_path:
        return None
    absolute = os.path.normpath(file_path if os.path.isabs(file_path) else os.path.join(cwd or root, file_path))
    candidates = [(absolute, os.path.normpath(root))]
    real = (os.path.realpath(absolute), os.path.realpath(root))
    if real != candidates[0]:
        candidates.append(real)
    for path, base in candidates:
        if path == base or path.startswith(base.rstrip(os.sep) + os.sep):
            rel = normalize_path(path, base)
            if not rel or rel == ".git" or rel.startswith(".git/"):
                return None
            return rel
    return None


def really_inside(path: str, root: str) -> bool:
    """Whether *path*, with every symlink resolved, is inside *root*: a file in the repo that links to
    one outside it (``src/notes.py -> ~/elsewhere/secret.py``) is not, so nothing reads it for the team."""
    real, base = os.path.realpath(path), os.path.realpath(root)
    return real == base or real.startswith(base.rstrip(os.sep) + os.sep)


def to_repo_pattern(raw: str, root: str | None) -> str:
    """Leniently turn user input (a path or glob, absolute or relative) into a repo-relative pattern.

    Absolute paths under *root* become relative; anything else is normalized as written. A trailing
    ``/`` is preserved so ``src/billing/`` keeps meaning "the whole directory".
    """
    text = (raw or "").strip()
    if not text:
        return ""
    trailing = text.endswith(("/", "\\"))
    rel = repo_relative(text, root) if root and os.path.isabs(text) else None
    out = rel if rel is not None else normalize_path(text, root)
    return out + "/" if out and trailing else out
