"""The ``ensemble`` command line.

``ensemble hook <event>`` runs on every agent tool call, so :func:`main` hands it straight to the
hook entry point without building the argument parser (which imports every command module). Other
commands import lazily too: the server (``serve``) and the MCP server (``mcp``) load only when used.
"""

from __future__ import annotations

import contextlib
import sys
from collections.abc import Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import argparse


def utf8_streams() -> None:
    """Read and write UTF-8 whatever the console's code page (Windows: cp1252 when piped, as hooks are).

    Claude Code sends hooks UTF-8; a prompt in Persian or a path with an accent must not arrive mangled
    or crash the hook, and ``✓`` must print. Undecodable bytes are replaced, never fatal."""
    for name in ("stdin", "stdout", "stderr"):
        stream = getattr(sys, name, None)
        encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "")
        reconfigure = getattr(stream, "reconfigure", None)
        if encoding != "utf8" and reconfigure is not None:
            with contextlib.suppress(OSError, ValueError):
                reconfigure(encoding="utf-8", errors="replace")


def main(argv: Sequence[str] | None = None) -> int:
    utf8_streams()
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 2 and args[0] == "hook":
        from ..integrations.claude_code.entry import main as hook_main  # noqa: PLC0415 (the fast path)

        return hook_main(args[1])
    if len(args) == 4 and args[0] == "hook" and args[1] == "--agent":
        from ..integrations.agents.entry import main as agent_hook_main  # noqa: PLC0415 (the fast path)

        return agent_hook_main(args[2], args[3])
    from .app import main as app_main  # noqa: PLC0415

    return app_main(args)


def build_parser() -> argparse.ArgumentParser:
    from .app import build_parser as build  # noqa: PLC0415

    return build()


__all__ = ["build_parser", "main"]
