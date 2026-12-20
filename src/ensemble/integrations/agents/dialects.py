"""Each agent's hook events, payloads and replies, translated to and from Claude Code's (stdlib only).

The handlers in :mod:`..claude_code.hooks` speak Claude Code: ``session_id``, ``cwd``, ``prompt``,
``tool_name`` (``Edit`` / ``MultiEdit`` / ``Write``), ``tool_input``; replies with
``hookSpecificOutput.additionalContext``, a ``permissionDecision`` of ``deny``, or a Stop
``decision: block``. A :class:`Dialect` maps an agent's native event to one of our events, its payload
to one or more Claude-shaped payloads (a Codex patch can change several files), and our reply back.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, cast

from ...domain import Agent
from ..claude_code.entry import HookPayload
from ..claude_code.events import HookEvent
from ..claude_code.render import HookOutput
from . import patch

Reply = dict[str, Any]


def merge(outputs: Sequence[HookOutput | None]) -> HookOutput | None:
    """One Claude-shaped reply from several (one per file of a patch): a denial wins, contexts add up."""
    given = [o for o in outputs if o]
    for o in given:
        inner = cast(Mapping[str, Any], o.get("hookSpecificOutput") or {})
        if inner.get("permissionDecision") == "deny":
            return o
    texts = [
        str(cast(Mapping[str, Any], o.get("hookSpecificOutput") or {}).get("additionalContext") or "") for o in given
    ]
    texts = list(dict.fromkeys(t for t in texts if t))
    if not given:
        return None
    if not texts:
        return given[0]
    first = cast(dict[str, Any], dict(given[0]))
    first["hookSpecificOutput"] = {**first.get("hookSpecificOutput", {}), "additionalContext": "\n\n".join(texts)}
    return cast(HookOutput, first)


def _context(out: HookOutput) -> str | None:
    inner = cast(Mapping[str, Any], out.get("hookSpecificOutput") or {})
    text = inner.get("additionalContext")
    return str(text) if text else None


def _denial(out: HookOutput) -> str | None:
    inner = cast(Mapping[str, Any], out.get("hookSpecificOutput") or {})
    return str(inner.get("permissionDecisionReason") or "") if inner.get("permissionDecision") == "deny" else None


def _block(out: HookOutput) -> str | None:
    return str(out.get("reason") or "") if out.get("decision") == "block" else None


@dataclass(frozen=True)
class Dialect:
    agent: Agent
    events: Mapping[str, HookEvent]
    """Native event name -> ours."""
    project_env: str | None = None
    """Variable holding the project directory when the payload has no ``cwd``."""

    def event(self, native: str) -> HookEvent | None:
        return self.events.get(native)

    def payloads(self, native: str, raw: Mapping[str, Any]) -> list[HookPayload]:
        """Claude-shaped payloads for one native hook call (none: nothing to do)."""
        base: dict[str, Any] = {k: raw[k] for k in ("session_id", "cwd", "prompt", "stop_hook_active") if k in raw}
        if "cwd" not in base and self.project_env and os.environ.get(self.project_env):
            base["cwd"] = os.environ[self.project_env]
        if "tool_name" not in raw:
            return [cast(HookPayload, base)]
        calls = self.tool_calls(str(raw.get("tool_name") or ""), raw.get("tool_input"))
        response = {"tool_response": raw["tool_response"]} if "tool_response" in raw else {}
        return [cast(HookPayload, {**base, "tool_name": t, "tool_input": i, **response}) for t, i in calls]

    def tool_calls(self, tool: str, tool_input: object) -> list[tuple[str, Any]]:
        return [(tool, tool_input)]

    def reply(self, native: str, out: HookOutput | None) -> Reply | None:
        """Our reply in Claude Code's format: Codex reads it as is."""
        return cast(Reply, out) if out else None


class Codex(Dialect):
    """Codex CLI: Claude Code's event names, payloads and replies; edits arrive as ``apply_patch``."""

    def tool_calls(self, tool: str, tool_input: object) -> list[tuple[str, Any]]:
        if tool == "apply_patch" and isinstance(tool_input, Mapping):
            return list(patch.as_tool_calls(tool_input))
        return [(tool, tool_input)]


GEMINI_TOOLS: Final[Mapping[str, str]] = {"write_file": "Write", "replace": "Edit"}


class Gemini(Dialect):
    """Gemini CLI: ``BeforeAgent`` is the prompt, ``AfterAgent`` the stop; ``write_file`` and ``replace``
    take ``file_path`` / ``content`` / ``old_string`` / ``new_string`` like Claude Code's tools."""

    def tool_calls(self, tool: str, tool_input: object) -> list[tuple[str, Any]]:
        return [(GEMINI_TOOLS.get(tool, tool), tool_input)]

    def reply(self, native: str, out: HookOutput | None) -> Reply | None:
        if not out:
            return None
        denied, blocked, text = _denial(out), _block(out), _context(out)
        if denied is not None:
            return {"decision": "deny", "reason": denied}
        if blocked is not None:  # AfterAgent: deny the reply, and the reason becomes the next prompt
            return {"decision": "deny", "reason": blocked}
        return {"hookSpecificOutput": {"hookEventName": native, "additionalContext": text}} if text else None


class Cursor(Dialect):
    """Cursor: ``conversation_id`` and ``workspace_roots`` instead of ``session_id`` and ``cwd``;
    ``afterFileEdit`` carries the file and its edits (there is no edit gate to check before). Only the
    session start can add to the agent's context; team updates otherwise reach it through MCP."""

    def payloads(self, native: str, raw: Mapping[str, Any]) -> list[HookPayload]:
        roots = raw.get("workspace_roots")
        base: dict[str, Any] = {"session_id": str(raw.get("conversation_id") or raw.get("session_id") or "")}
        if isinstance(roots, list) and roots and isinstance(roots[0], str):
            base["cwd"] = roots[0]
        if isinstance(raw.get("prompt"), str):
            base["prompt"] = raw["prompt"]
        if native == "afterFileEdit":
            edits = raw.get("edits") if isinstance(raw.get("edits"), list) else []
            tool_input = {"file_path": raw.get("file_path") or "", "edits": edits}
            return [cast(HookPayload, {**base, "tool_name": "MultiEdit", "tool_input": tool_input})]
        return [cast(HookPayload, base)]

    def reply(self, native: str, out: HookOutput | None) -> Reply | None:
        if native == "beforeSubmitPrompt":
            return {"continue": True}
        text = _context(out) if out else None
        return {"additional_context": text} if native == "sessionStart" and text else None


_CLAUDE_EVENTS: Final[Mapping[str, HookEvent]] = {
    "SessionStart": "session-start",
    "UserPromptSubmit": "user-prompt-submit",
    "PreToolUse": "pre-tool-use",
    "PostToolUse": "post-tool-use",
    "Stop": "stop",
    "SessionEnd": "session-end",
}

DIALECTS: Final[Mapping[str, Dialect]] = {
    "codex": Codex("codex", _CLAUDE_EVENTS),
    "gemini": Gemini(
        "gemini",
        {
            "SessionStart": "session-start",
            "BeforeAgent": "user-prompt-submit",
            "BeforeTool": "pre-tool-use",
            "AfterTool": "post-tool-use",
            "AfterAgent": "stop",
            "SessionEnd": "session-end",
        },
        project_env="GEMINI_PROJECT_DIR",
    ),
    "cursor": Cursor(
        "cursor",
        {
            "sessionStart": "session-start",
            "beforeSubmitPrompt": "user-prompt-submit",
            "afterFileEdit": "post-tool-use",
            "stop": "stop",
            "sessionEnd": "session-end",
        },
    ),
}
