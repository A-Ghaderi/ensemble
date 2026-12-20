"""Which versions of Ensemble work together (stdlib only: hooks import it).

A team updates one machine at a time, so a server meets clients older and newer than itself. Each side
names the oldest version of the other it still works with. The server refuses a client older than
:data:`MIN_CLIENT` with HTTP 426 and says how to update; a client warns (``ensemble doctor``) about a
server older than :data:`MIN_SERVER`. Raise them only when a change really breaks the older side.
"""

from __future__ import annotations

import os
import re
from typing import Final

from . import __version__

MIN_CLIENT: Final = "0.1.0"
"""The oldest ``ensemble`` (hooks, CLI, daemon, MCP server) this server accepts."""
MIN_SERVER: Final = "0.1.0"
"""The oldest server this client works with."""

CLIENT_AGENTS: Final = ("ensemble-client/", "ensemble-daemon/")
UPDATE_HINT: Final = "ensemble update"

_NUMBERS = re.compile(r"^\s*v?(\d+)(?:\.(\d+))?(?:\.(\d+))?")


def parse(version: str) -> tuple[int, int, int]:
    """``"0.2.1rc1+g3"`` → ``(0, 2, 1)``; anything unreadable → ``(0, 0, 0)``."""
    match = _NUMBERS.match(version or "")
    if not match:
        return (0, 0, 0)
    major, minor, patch = (int(g) if g else 0 for g in match.groups())
    return (major, minor, patch)


def older(version: str, than: str) -> bool:
    return parse(version) < parse(than)


def client_version(user_agent: str) -> str | None:
    """The Ensemble version in a client's ``User-Agent``, or ``None`` for anything else (a browser)."""
    for prefix in CLIENT_AGENTS:
        if user_agent.startswith(prefix):
            rest = user_agent[len(prefix) :].split()
            return rest[0] if rest else ""
    return None


def too_old_client(version: str, minimum: str = MIN_CLIENT) -> str:
    return (
        f"Ensemble {version or '(unknown)'} on this machine is too old for this server (it runs {__version__} "
        f"and needs {minimum} or newer). Update with `{UPDATE_HINT}`, then try again."
    )


def build() -> str:
    """This install's identity: the version plus when its files were written.

    The version alone doesn't change between commits of an install from git, so a daemon or local server
    started before ``ensemble update`` compares this to notice it runs old code.
    """
    try:
        stamp = int(os.path.getmtime(os.path.join(os.path.dirname(__file__), "__init__.py")))
    except OSError:
        stamp = 0
    return f"{__version__}+{stamp}"
