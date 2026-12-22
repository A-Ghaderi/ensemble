"""Ensemble MCP server (``ensemble mcp``, stdio): wires :class:`~.tools.Tools` into the MCP SDK.

Gives any MCP-capable agent (Claude Code, Codex, Cursor, ...) deliberate coordination tools on top of
the automatic hooks. This module only adds what the protocol needs on top of the Tools methods: the
server instructions, one description and behaviour hints per tool, and the translation of each
method's ``Doc`` parameter annotations into the pydantic ``Field`` descriptions the SDK puts in the
input schema. It is the only module that imports the SDK, and does so lazily (see CONTRIBUTING.md).
"""

from __future__ import annotations

import inspect
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Any, Final, get_args, get_origin

from ... import __version__
from ...client import ledger, load_config
from .tools import Doc, Tools

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

SERVER_NAME: Final = "ensemble"

INSTRUCTIONS: Final = "\n".join(
    (
        "Ensemble coordinates you with your teammates' coding agents working on this same repo.",
        "1. Your session starts with a briefing of teammates' work; call team_status only when you need more.",
        "2. For work across several files or longer than a few minutes: declare_intent (title + files/globs + "
        "symbols) and read the overlaps it returns. A small change needs none: edits are shared as you make them.",
        "3. Edits are checked automatically (check_conflicts is for planning ahead). Never work around a deny: "
        "request_handoff / send_message or ask the user.",
        "4. Read inbox when told you have notifications; answer teammates with send_message.",
        "5. `ensemble land` marks your intent done when your work lands; complete_intent is for a handoff note or "
        "finishing without landing. record_decision for conventions others must follow.",
    )
)


@dataclass(frozen=True)
class ToolSpec:
    """How one :class:`Tools` method is presented to agents. Parameters come from the method itself."""

    description: str
    read_only: bool = False
    idempotent: bool = False


TOOL_SPECS: Final[Mapping[str, ToolSpec]] = {
    "team_status": ToolSpec(
        "See what the rest of the team's agents are doing on this repo right now: active agents and their focus, "
        "declared intents, claimed files, hot files and team decisions. Call at the start of a task and before "
        "choosing what to work on.",
        read_only=True,
    ),
    "declare_intent": ToolSpec(
        "Announce the work you are about to do BEFORE starting any multi-file change or refactor. Shares your plan "
        "with teammates' agents, optionally claims the files for the life of the intent, and returns overlaps with "
        "others' work plus advice. Keep the returned intent id for update_intent / complete_intent.",
    ),
    "update_intent": ToolSpec(
        "Change one of your intents when the plan changes: status (active|blocked|paused|done|abandoned), "
        "description, files or symbols. Does not change claims (use claim / release).",
        idempotent=True,
    ),
    "complete_intent": ToolSpec(
        "Mark your intent done when the work is finished (or handed off). Releases its claims and shares the "
        "summary + optional handoff note with the team.",
        idempotent=True,
    ),
    "check_conflicts": ToolSpec(
        "Check whether files are safe to edit given teammates' claims, recent edits and intents. Returns "
        "allow / warn / deny per file with reasons. Use before editing files outside your declared intent or "
        "when planning which files to touch. Pass symbols (functions/classes) for symbol-level precision.",
        read_only=True,
    ),
    "claim": ToolSpec(
        "Take a lease on files or globs (e.g. `src/billing/**`) so others' agents are warned (soft) or blocked "
        "(exclusive) from editing them. Use exclusive only for risky refactors/migrations; claims expire.",
    ),
    "release": ToolSpec(
        "Release your claims by file/pattern or claim id. With no arguments, releases every claim held by this "
        "session. Release as soon as you are done so others are unblocked.",
        idempotent=True,
    ),
    "send_message": ToolSpec(
        'Send a short message to a teammate (by member name) or "all". It is injected into their agent\'s '
        "context. Use to coordinate overlapping work or answer a handoff request.",
    ),
    "inbox": ToolSpec(
        "Read your unread notifications (messages, handoff requests, overlap and edit-impact alerts) and mark "
        "them read. Call when told you have notifications, or between steps of long tasks.",
    ),
    "request_handoff": ToolSpec(
        "Ask whoever holds a claim on a file to release it (e.g. after check_conflicts returned deny). Notifies "
        "the holder; then work on something else and check inbox later.",
    ),
    "record_decision": ToolSpec(
        'Record a team-wide decision or convention others\' agents must follow (e.g. "All money is Decimal"). '
        "Broadcast to the team and shown in every new session's briefing.",
    ),
    "list_decisions": ToolSpec(
        "List or search active team decisions (conventions, architectural choices). Check before choosing an "
        "approach that others might have already decided.",
        read_only=True,
    ),
    "rate_warning": ToolSpec(
        "Tell Ensemble whether one of its warnings (reference w12 or n34, shown with the warning) was right. Call "
        "it when a warning turned out wrong, stale or noisy, with a one-sentence reason; rating useful ones is "
        "optional. It changes nothing about the work, it helps the team tune Ensemble.",
        idempotent=True,
    ),
    "file_history": ToolSpec(
        "Who claims, recently edited, or plans to change a file, and which files import it. Use before "
        "changing a shared module's interface.",
        read_only=True,
    ),
}
"""Every tool, in the order agents see them. Keys are :class:`Tools` method names."""


class _ToolFunction:
    """A bound :class:`Tools` method whose signature carries pydantic ``Field`` descriptions.

    The SDK builds a tool's input schema from ``inspect.signature(fn, eval_str=True)``, which honours
    ``__signature__``; it calls the tool with keyword arguments only.
    """

    def __init__(self, method: Callable[..., str], root: str | None = None) -> None:
        from pydantic import Field  # noqa: PLC0415 (lazy: pydantic ships with the SDK, see module docstring)

        signature = inspect.signature(method, eval_str=True)
        params = [p.replace(annotation=_with_fields(p.annotation, Field)) for p in signature.parameters.values()]
        self.__signature__ = signature.replace(parameters=params)
        self.__name__ = method.__name__
        self.__doc__ = method.__doc__
        self._method = method
        self._root = root

    def __call__(self, **arguments: Any) -> str:
        result = self._method(**arguments)
        # what this put in the agent's context, for ``ensemble report`` (the size, never the text)
        ledger.record(self._root, {"kind": "mcp", "tool": self.__name__, "chars": len(result)})
        return result


def _with_fields(annotation: Any, field: Callable[..., Any]) -> Any:
    """``Annotated[T, Doc(text)]`` → ``Annotated[T, Field(description=text)]``; other annotations unchanged."""
    if get_origin(annotation) is not Annotated:
        return annotation
    base, *metadata = get_args(annotation)
    converted: Any = base
    for item in metadata:  # nested Annotated flattens, so this rebuilds Annotated[base, *metadata]
        converted = Annotated[converted, field(description=item.description) if isinstance(item, Doc) else item]
    return converted


def build_server(tools: Tools) -> MCPServer:
    """An MCP server exposing every tool in :data:`TOOL_SPECS`, backed by *tools*."""
    from mcp.server.mcpserver import MCPServer  # noqa: PLC0415 (lazy: keeps integrations stdlib-only at import)
    from mcp.types import ToolAnnotations  # noqa: PLC0415 (lazy: as above)

    server = MCPServer(SERVER_NAME, instructions=INSTRUCTIONS, version=__version__)
    for name, spec in TOOL_SPECS.items():
        server.add_tool(
            _ToolFunction(getattr(tools, name), tools.root),
            name=name,
            description=spec.description,
            structured_output=False,
            annotations=ToolAnnotations(
                read_only_hint=spec.read_only,
                idempotent_hint=spec.idempotent or spec.read_only,
                destructive_hint=False,
                open_world_hint=False,
            ),
        )
    return server


def main() -> None:
    """Serve the tools over stdio for the checkout in the current directory."""
    cwd = os.getcwd()
    build_server(Tools(load_config(cwd), cwd=cwd)).run("stdio")


if __name__ == "__main__":
    main()
