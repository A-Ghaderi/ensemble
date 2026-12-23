"""``ensemble hook <event>``: the process Claude Code starts for every hook (stdlib only).

``PostToolUse`` runs after *every* tool call so teammates' updates reach the agent within one step,
not one prompt. For tools that don't edit files that path must cost next to nothing, so it imports
only configuration and the daemon link, asks the checkout's daemon (about 1 ms over a Unix socket)
and never touches the network: with no daemon running it says nothing. Every other event goes
through :mod:`.hooks`, which talks to the server.
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback
from collections.abc import Mapping
from typing import Any, TextIO, TypedDict, cast

from ...client.config import config_home, load_config
from . import shell_edits
from .events import EDIT_TOOLS, HookEvent
from .render import HookOutput, context_output, format_notifications
from .shell import SHELL_TOOL, shell_write_targets

MAX_NOTIFICATIONS = 20
MAX_DEBUG_LOG = 2_000_000


class HookPayload(TypedDict, total=False):
    """The subset of Claude Code's hook input we read (every field is optional to us)."""

    session_id: str
    cwd: str
    hook_event_name: str
    prompt: str
    tool_name: str
    tool_input: Mapping[str, Any]
    tool_response: object
    stop_hook_active: bool


def parse_payload(raw: str) -> HookPayload:
    """The hook input as a JSON object (``{}`` for empty input or a non-object)."""
    data = json.loads(raw) if raw.strip() else {}
    return cast(HookPayload, data) if isinstance(data, dict) else {}


def debug(message: str) -> None:
    """Append to ``<config_home>/hook.log`` when ``ENSEMBLE_DEBUG=1`` (hooks must never write to stderr)."""
    if os.environ.get("ENSEMBLE_DEBUG") != "1":
        return
    try:
        os.makedirs(config_home(), exist_ok=True)
        path = os.path.join(config_home(), "hook.log")
        if os.path.exists(path) and os.path.getsize(path) > MAX_DEBUG_LOG:
            os.replace(path, path + ".1")  # one older log kept, so the two together stay small
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")
    except OSError:
        pass


def quick_updates(event: HookEvent, payload: HookPayload) -> HookOutput | None:
    """Team updates from the daemon only (no network): for tool calls that don't edit files."""
    from . import local  # noqa: PLC0415 (only this path needs the daemon link)
    from .sessions import SessionCache  # noqa: PLC0415

    cfg = load_config(payload.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    if not cfg.complete:
        return None
    session_id = SessionCache(cfg, str(payload.get("session_id") or "")).load()
    if not session_id:
        return None
    notes = local.updates(cfg, session_id)
    return context_output(event, format_notifications(notes[:MAX_NOTIFICATIONS])) if notes else None


def is_quick(event: str, payload: HookPayload) -> bool:
    """After a tool that edits nothing: the daemon's inbox only. A shell command the check before it
    saw writing files is recorded, so it takes the full path."""
    if event != "post-tool-use" or payload.get("tool_name") in EDIT_TOOLS:
        return False
    return not (payload.get("tool_name") == SHELL_TOOL and shell_edits.waiting(payload.get("tool_use_id")))


def writes_nothing(event: str, payload: HookPayload) -> bool:
    """A shell command whose text shows no file it writes: nothing to check before it runs."""
    if event != "pre-tool-use" or payload.get("tool_name") != SHELL_TOOL:
        return False
    tool_input = payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    return not (isinstance(command, str) and shell_write_targets(command))


def main(event: str, stdin: TextIO | None = None, stdout: TextIO | None = None) -> int:
    """Hook entry point. Always returns 0: a coordination hiccup must never break the agent."""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    started = time.monotonic()
    output: HookOutput | None = None
    try:
        payload = parse_payload(stdin.read())
        if writes_nothing(event, payload):
            output = None
        elif is_quick(event, payload):
            output = quick_updates("post-tool-use", payload)
        else:
            from .hooks import run  # noqa: PLC0415 (the network path)

            output = run(event, payload)
        if output:
            stdout.write(json.dumps(output) + "\n")
            stdout.flush()
    except Exception:  # fail open on anything; details go to the debug log
        debug(f"{event}: internal error\n{traceback.format_exc()}")
        return 0
    debug(f"{event}: {'output' if output else 'no output'} in {(time.monotonic() - started) * 1000:.1f} ms")
    return 0
