"""Translate Claude Code's file-editing tool calls into code-intelligence questions.

This is the only place that knows the shapes of Claude Code's ``Edit`` / ``MultiEdit`` / ``Write`` /
``NotebookEdit`` tool inputs; :mod:`ensemble.codeintel` stays agent-agnostic.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from ...codeintel import interface_changes, line_delta, signatures, symbols_of_rewrite, symbols_of_snippets
from .events import EDIT_TOOL_MATCHER, EDIT_TOOLS

__all__ = [
    "EDIT_TOOLS",
    "EDIT_TOOL_MATCHER",
    "AppliedEdit",
    "applied",
    "pending_symbols",
    "target_path",
]


ToolInput = Mapping[str, Any]


@dataclass(frozen=True)
class AppliedEdit:
    symbols: list[str]
    lines_added: int
    lines_removed: int
    signatures: list[str] = field(default_factory=list)
    """Header lines of the definitions it wrote or changed (no bodies)."""
    interface: list[dict[str, str | None]] = field(default_factory=list)
    """Public definitions whose header line it changed or that it removed (see ``interface_changes``)."""


def target_path(tool_input: ToolInput) -> str:
    """The file a tool call edits (``""`` if none)."""
    return str(tool_input.get("file_path") or tool_input.get("notebook_path") or "")


def _replacements(tool_name: str, tool_input: ToolInput) -> list[tuple[str, str]]:
    if tool_name == "Edit":
        return [(str(tool_input.get("old_string") or ""), str(tool_input.get("new_string") or ""))]
    if tool_name == "MultiEdit":
        edits = tool_input.get("edits") or []
        return [
            (str(e.get("old_string") or ""), str(e.get("new_string") or "")) for e in edits if isinstance(e, Mapping)
        ]
    return []


def pending_symbols(path: str, current: str | None, tool_name: str, tool_input: ToolInput) -> list[str]:
    """Symbols an edit is *about to* touch, located in the file's current content (PreToolUse)."""
    current = current or ""
    if tool_name == "Write":
        return symbols_of_rewrite(path, current, str(tool_input.get("content") or ""))
    return symbols_of_snippets(path, current, (old for old, _ in _replacements(tool_name, tool_input)))


def applied(
    path: str, content_after: str, tool_name: str, tool_input: ToolInput, before: str | None = None
) -> AppliedEdit:
    """Symbols and line deltas of an edit that has *already* been applied (PostToolUse). *before* is the
    file as it was, when known (a ``Write`` replaces it whole; edits carry the text they replaced)."""
    if tool_name == "Write":
        interface = interface_changes(path, [before], content_after) if before else []
        return AppliedEdit([], len(content_after.splitlines()), 0, signatures(content_after, path), interface)
    pairs = _replacements(tool_name, tool_input)
    added = removed = 0
    for old, new in pairs:
        a, r = line_delta(old, new)
        added, removed = added + a, removed + r
    symbols = symbols_of_snippets(path, content_after, (new for _, new in pairs if new))
    interface = interface_changes(path, (old for old, _ in pairs if old), content_after, (new for _, new in pairs))
    return AppliedEdit(symbols, added, removed, signatures(content_after, path, symbols), interface)
