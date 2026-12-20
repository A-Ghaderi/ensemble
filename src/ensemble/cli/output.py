"""Terminal output for the ``ensemble`` command: ANSI styling (only on a TTY), JSON dumps and list helpers.

Commands print through these helpers so colour handling and the ✓/✗ vocabulary stay consistent.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

OK: Final = "✓"
BAD: Final = "✗"


class Style:
    """ANSI styling that degrades to plain text when disabled (pipes, ``NO_COLOR``)."""

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def _wrap(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.enabled else text

    def bold(self, text: str) -> str:
        return self._wrap("1", text)

    def dim(self, text: str) -> str:
        return self._wrap("2", text)

    def red(self, text: str) -> str:
        return self._wrap("31", text)

    def green(self, text: str) -> str:
        return self._wrap("32", text)

    def yellow(self, text: str) -> str:
        return self._wrap("33", text)

    def cyan(self, text: str) -> str:
        return self._wrap("36", text)


style = Style(sys.stdout.isatty() and not os.environ.get("NO_COLOR"))

_SEVERITY_STYLE: Final[Mapping[str, Callable[[str], str]]] = {
    "block": style.red,
    "high": style.red,
    "medium": style.yellow,
    "low": style.cyan,
    "info": style.dim,
}
"""Colour per :data:`ensemble.domain.SEVERITIES` value (keyed by ``str``: the server may add levels)."""


def me() -> str:
    """How the user can run *this* ``ensemble`` again, for commands we print for them to type.

    ``ensemble`` when it is on ``PATH``; else the full path of the script that is running (a virtualenv
    install nobody activated), else ``python -m ensemble`` with this interpreter.
    """
    found = shutil.which("ensemble")
    script = os.path.realpath(sys.argv[0]) if sys.argv and sys.argv[0] else ""
    if found and (os.path.basename(script) != "ensemble" or os.path.realpath(found) == script):
        return "ensemble"
    if os.path.basename(script) == "ensemble" and os.path.isfile(script):
        return shlex.quote(sys.argv[0] if os.path.isabs(sys.argv[0]) else script)
    return f"{shlex.quote(sys.executable)} -m ensemble"


def out(text: str = "") -> None:
    print(text)


def err(text: str) -> None:
    print(text, file=sys.stderr)


def done(text: str) -> None:
    """A success line: ``✓ text``."""
    out(f"{style.green(OK)} {text}")


def check_line(ok: bool, label: str, fix: str = "") -> None:
    """``✓ label`` or ``✗ label  → fix``."""
    mark = style.green(OK) if ok else style.red(BAD)
    out(f"{mark} {label}" + ("" if ok or not fix else style.dim(f"  → {fix}")))


def section(title: str) -> None:
    out(style.bold(f"\n{title}"))


def dump_json(data: Any) -> None:
    out(json.dumps(data, indent=2, default=str))


def severity(level: str) -> str:
    """*level* coloured by how serious it is."""
    return _SEVERITY_STYLE.get(level, style.dim)(level)


def listing(items: Sequence[str], limit: int) -> str:
    """Comma-separated first *limit* items (for scopes, members, symbols)."""
    return ", ".join(items[:limit])
