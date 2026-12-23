"""The Claude Code lifecycle events Ensemble hooks into, named once for the hooks and the installer.

Each event has two spellings: our ``ensemble hook <event>`` subcommand (kebab-case, what the
installer writes into ``.claude/settings.json``) and Claude Code's own event name (what Claude Code
expects back in ``hookSpecificOutput.hookEventName``).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final, Literal, TypeGuard, get_args

HookEvent = Literal["session-start", "user-prompt-submit", "pre-tool-use", "post-tool-use", "stop", "session-end"]
HOOK_EVENTS: Final[tuple[HookEvent, ...]] = get_args(HookEvent)

ClaudeEvent = Literal["SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop", "SessionEnd"]

CLAUDE_EVENTS: Final[Mapping[HookEvent, ClaudeEvent]] = {
    "session-start": "SessionStart",
    "user-prompt-submit": "UserPromptSubmit",
    "pre-tool-use": "PreToolUse",
    "post-tool-use": "PostToolUse",
    "stop": "Stop",
    "session-end": "SessionEnd",
}


def is_hook_event(name: str) -> TypeGuard[HookEvent]:
    return name in HOOK_EVENTS


EDIT_TOOLS: Final[frozenset[str]] = frozenset({"Edit", "MultiEdit", "Write", "NotebookEdit"})
"""Claude Code tools that change files (their pre/post hooks check and record edits)."""
EDIT_TOOL_MATCHER: Final = "Edit|Write|MultiEdit|NotebookEdit"
"""Hook matcher selecting :data:`EDIT_TOOLS` in ``.claude/settings.json``."""
PRE_EDIT_MATCHER: Final = EDIT_TOOL_MATCHER + "|Bash"
"""What PreToolUse checks: the edit tools, and shell commands (``sed -i``, redirects) that write files."""
