"""The ``ensemble`` command line.

``ensemble hook <event>`` runs on every agent tool call, so :func:`main` hands it straight to the
hook entry point without building the argument parser (which imports every command module). Other
commands import lazily too: the server (``serve``) and the MCP server (``mcp``) load only when used.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import argparse


def main(argv: Sequence[str] | None = None) -> int:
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
