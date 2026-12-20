"""What hooks print back to Claude Code: injected context, permission denials and Stop blocks."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final, Literal, TypedDict

from ...humanize import truncate
from ...untrusted import clip as clip_quoted
from ...untrusted import with_notice
from .events import CLAUDE_EVENTS, HookEvent

MAX_CONTEXT: Final = 9000
NOTIFICATION_BODY_CHARS: Final = 400
# notification kinds whose body a teammate wrote: never part of a Stop block, which the agent must act on
AUTHORED_KINDS: Final = frozenset(
    {"message", "handoff_request", "handoff", "claim_overlap", "decision", "intent_overlap"}
)

WARNING_KINDS: Final = frozenset({"edit_impact", "intent_overlap", "claim_overlap", "merge_risk"})
"""Notifications that warn about someone else's work: shown with a reference to rate them by."""


class HookSpecificOutput(TypedDict, total=False):
    hookEventName: str
    additionalContext: str
    permissionDecision: str
    permissionDecisionReason: str


class ContextOutput(TypedDict):
    hookSpecificOutput: HookSpecificOutput


class BlockOutput(TypedDict):
    """``Stop`` hooks only: keep the agent working, with *reason* as its next instruction."""

    decision: Literal["block"]
    reason: str


HookOutput = ContextOutput | BlockOutput


def context_output(event: HookEvent, text: str) -> ContextOutput | None:
    """Inject *text* into the agent's context (``None`` when there is nothing to say)."""
    if not text.strip():
        return None
    return {"hookSpecificOutput": {"hookEventName": CLAUDE_EVENTS[event], "additionalContext": clip(text)}}


def deny_output(reason: str) -> ContextOutput:
    return {
        "hookSpecificOutput": {
            "hookEventName": CLAUDE_EVENTS["pre-tool-use"],
            "permissionDecision": "deny",
            "permissionDecisionReason": clip(reason),
        }
    }


def block_output(reason: str) -> BlockOutput:
    return {"decision": "block", "reason": clip(reason)}


def clip(text: str) -> str:
    return truncate(text, MAX_CONTEXT, marker="\n…(truncated)")


def format_notifications(notes: Sequence[Mapping[str, Any]]) -> str:
    """Compact bullet list of notifications for injection into the agent's context."""
    if not notes:
        return ""
    lines = ["[Ensemble] Team updates:"]
    rated = False
    for note in notes:
        severity = note.get("severity") or "info"
        tag = "" if severity == "info" else f"({severity}) "
        body = clip_quoted(note.get("body"), NOTIFICATION_BODY_CHARS)
        ref = f" [n{note['id']}]" if note.get("kind") in WARNING_KINDS and isinstance(note.get("id"), int) else ""
        rated = rated or bool(ref)
        lines.append(f"- {tag}{note.get('title', '')}" + (f": {body}" if body else "") + ref)
    if rated:
        lines.append("(A warning [n…] that turns out wrong or not useful: say so with the rate_warning tool.)")
    return with_notice("\n".join(lines))


def urgent_stop_reason(notes: Sequence[Mapping[str, Any]]) -> str:
    """Why the agent should not stop yet: urgent team updates arrived while it worked."""
    titles_only = [{**n, "body": ""} if n.get("kind") in AUTHORED_KINDS else n for n in notes]
    return (
        format_notifications(titles_only)
        + "\n\nThese urgent updates arrived while you were working. Before finishing, check whether they "
        "affect what you just did (re-read the files involved, resolve any overlap, or tell the user), "
        "then finish. Ensemble will not interrupt again for these."
    )
