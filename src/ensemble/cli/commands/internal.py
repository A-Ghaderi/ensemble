"""Commands that agents run, not people: ``hook`` (Claude Code hooks) and ``mcp`` (the MCP server on stdio)."""

from __future__ import annotations

import argparse

from ...integrations.claude_code import hooks
from ...integrations.claude_code.events import HOOK_EVENTS
from ...integrations.claude_code.installer import MCP_INSTALL_HINT
from ..context import CliError
from . import Registry


def register(r: Registry) -> None:
    p = r.add("hook", hook, "Claude Code hook handler (reads JSON on stdin)")
    # No argparse `choices`: an unknown event must exit 0 silently rather than break the agent.
    p.add_argument("event", help=" | ".join(HOOK_EVENTS) + " (with --agent: that agent's own event name)")
    p.add_argument("--agent", help="codex | gemini | cursor: translate that agent's hook payloads and replies")
    p.add_argument(
        "--plugin", action="store_true", help="run by the Ensemble plugin (Claude Code, or with --agent codex: Codex)"
    )
    r.add("mcp", mcp, "run the MCP server on stdio")


def hook(a: argparse.Namespace) -> int:
    if a.agent and a.plugin:
        from ...integrations.agents.plugin import main as agent_plugin_hook  # noqa: PLC0415

        return agent_plugin_hook(a.agent, a.event)
    if a.agent:
        from ...integrations.agents.entry import main as agent_hook  # noqa: PLC0415

        return agent_hook(a.agent, a.event)
    if a.plugin:
        from ...integrations.claude_code.plugin import main as plugin_hook  # noqa: PLC0415

        return plugin_hook(a.event)
    return hooks.main(a.event)


def mcp(_: argparse.Namespace) -> int:
    import importlib.util  # noqa: PLC0415

    if importlib.util.find_spec("mcp") is None:
        raise CliError(f"the MCP server needs the mcp extra: {MCP_INSTALL_HINT}")
    from ...integrations.mcp import server  # noqa: PLC0415 (lazy: the MCP SDK is an optional extra)

    server.main()
    return 0
