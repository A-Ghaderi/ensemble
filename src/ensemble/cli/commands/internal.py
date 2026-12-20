"""Commands that agents run, not people: ``hook`` (Claude Code hooks) and ``mcp`` (the MCP server on stdio)."""

from __future__ import annotations

import argparse

from ...integrations.claude_code import hooks
from ...integrations.claude_code.events import HOOK_EVENTS
from . import Registry


def register(r: Registry) -> None:
    p = r.add("hook", hook, "Claude Code hook handler (reads JSON on stdin)")
    # No argparse `choices`: an unknown event must exit 0 silently rather than break the agent.
    p.add_argument("event", help=" | ".join(HOOK_EVENTS))
    r.add("mcp", mcp, "run the MCP server on stdio")


def hook(a: argparse.Namespace) -> int:
    return hooks.main(a.event)


def mcp(_: argparse.Namespace) -> int:
    from ...integrations.mcp import server  # noqa: PLC0415 (lazy: the MCP SDK is an optional extra)

    server.main()
    return 0
