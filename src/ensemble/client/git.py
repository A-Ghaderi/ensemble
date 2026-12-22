"""Minimal git queries used to describe a session (branch, head) and find the repo root.

Every call has a short timeout and returns ``None`` instead of raising: git being absent or slow must
never break an agent.
"""

from __future__ import annotations

import subprocess

DEFAULT_TIMEOUT = 2.0


def run(*args: str, cwd: str | None = None, timeout: float = DEFAULT_TIMEOUT) -> str | None:
    """stdout of ``git <args>`` (unstripped), or ``None`` on any failure."""
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def _value(*args: str, cwd: str | None, timeout: float) -> str | None:
    out = run(*args, cwd=cwd, timeout=timeout)
    value = out.strip() if out else ""
    return value if value and value != "HEAD" else None


def branch(cwd: str, timeout: float = DEFAULT_TIMEOUT) -> str | None:
    """Current branch name (``None`` when detached or not a repo)."""
    return _value("rev-parse", "--abbrev-ref", "HEAD", cwd=cwd, timeout=timeout)


def head(cwd: str, timeout: float = DEFAULT_TIMEOUT) -> str | None:
    """Abbreviated commit hash of HEAD."""
    return _value("rev-parse", "--short", "HEAD", cwd=cwd, timeout=timeout)


def toplevel(cwd: str, timeout: float = DEFAULT_TIMEOUT) -> str | None:
    """Absolute path of the enclosing work tree."""
    out = run("rev-parse", "--show-toplevel", cwd=cwd, timeout=timeout)
    return out.strip() or None if out else None
