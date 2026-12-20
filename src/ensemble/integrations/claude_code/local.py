"""The hooks' side of the daemon link: ask the checkout's daemon instead of the server when possible.

Every function returns ``None`` when no daemon answers (or it is disabled, or the platform has no
Unix sockets), and callers then fall back to the server. Imports nothing heavy: this is on the path
of every tool call.
"""

from __future__ import annotations

from typing import Any, Final

from ...client.config import Config
from ...daemon import control, protocol
from ...daemon.runtime import SUPPORTED, Runtime

ANNOUNCE_TIMEOUT: Final = 0.2
UPDATES_TIMEOUT: Final = 0.5


def runtime(cfg: Config) -> Runtime | None:
    if not SUPPORTED or not cfg.root or control.disabled(cfg):
        return None
    return Runtime.for_root(cfg.root)


def updates(cfg: Config, session_id: str, min_severity: str | None = None) -> list[dict[str, Any]] | None:
    """Pending notes for the session from the daemon's mirror; ``None`` if the daemon can't answer."""
    rt = runtime(cfg)
    if rt is None:
        return None
    request: protocol.Message = {"op": "updates", "session": session_id}
    if min_severity:
        request["min_severity"] = min_severity
    reply = protocol.ask(rt.socket_path, request, UPDATES_TIMEOUT)
    if not reply or not reply.get("ok") or not isinstance(reply.get("notes"), list):
        return None
    return [note for note in reply["notes"] if isinstance(note, dict)]


def announce(cfg: Config, op: str, path: str) -> bool:
    """Tell the watcher a hooked session is about to edit / has edited *path* (so it won't report it)."""
    rt = runtime(cfg)
    if rt is None:
        return False
    reply = protocol.ask(rt.socket_path, {"op": op, "path": path}, ANNOUNCE_TIMEOUT)
    return bool(reply and reply.get("ok"))


def send(cfg: Config, action: str, body: dict[str, Any]) -> bool:
    """Hand a write (``record_edit`` / ``heartbeat``) to the daemon to deliver in the background."""
    rt = runtime(cfg)
    if rt is None:
        return False
    reply = protocol.ask(rt.socket_path, {"op": "send", "action": action, "body": body}, ANNOUNCE_TIMEOUT)
    return bool(reply and reply.get("ok"))


def ensure_running(cfg: Config) -> None:
    """Start the checkout's daemon if none runs (returns at once; the daemon comes up in the background)."""
    rt = runtime(cfg)
    if rt is not None:
        control.ensure(rt)
