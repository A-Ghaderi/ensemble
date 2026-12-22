"""The member's undelivered notifications, mirrored in memory from the server's inbox stream.

Hooks ask the daemon "anything new for session S?" after every tool call; the answer comes from this
mirror in about a millisecond instead of an HTTP round trip. Each (re)connection replays every
unacknowledged notification (``after=0``) and rebuilds the mirror from scratch, so frames missed
while disconnected can't leave stale entries behind. While disconnected the inbox reports itself
offline and hooks fall back to asking the server.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from typing import Any

from ..domain import severity_rank

Note = dict[str, Any]

MAX_NOTES = 2000
"""Undelivered notes kept: ones for sessions that never ask (ended, or another agent's) would otherwise
pile up in a daemon that runs all week. The oldest go first; a hook shows at most 20 anyway."""


class Inbox:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._notes: dict[int, Note] = {}
        self._staging: dict[int, Note] | None = None
        self.live = False
        self.received = 0

    # ------------------------------------------------------------------ fed by the stream thread
    def reset(self) -> None:
        """A new connection: build a fresh mirror; the old one keeps answering until :meth:`ready`."""
        with self._lock:
            self._staging = {}

    def ready(self) -> None:
        """The replay is complete (first keep-alive or idle point after connecting)."""
        with self._lock:
            if self._staging is not None:
                self._notes, self._staging = self._staging, None
            self.live = True

    def offline(self) -> None:
        with self._lock:
            self.live = False
            self._staging = None

    def add(self, note: Mapping[str, Any]) -> None:
        note_id = note.get("id")
        if not isinstance(note_id, int) or note.get("delivered_at") or note.get("acked_at"):
            return
        with self._lock:
            target = self._staging if self._staging is not None else self._notes
            target[note_id] = dict(note)
            self.received += 1
            while len(target) > MAX_NOTES:
                del target[min(target)]  # ids grow with time: the smallest is the oldest

    def read(self, ids: list[int]) -> None:
        """Delivered or acknowledged elsewhere (another session, the dashboard, the CLI)."""
        with self._lock:
            for note_id in ids:
                self._notes.pop(note_id, None)
                if self._staging is not None:
                    self._staging.pop(note_id, None)

    # ------------------------------------------------------------------ asked by hooks
    def take(self, session_id: str | None, min_severity: str | None = None, limit: int = 20) -> list[Note]:
        """Remove and return the session's pending notes, oldest first (urgent ones only with *min_severity*).

        A note addressed to a specific session goes only to that session; others go to whichever of
        the member's sessions asks first, as with the server's own ``mark_delivered`` polling.
        """
        floor = severity_rank(min_severity) if min_severity else 0
        with self._lock:
            chosen = [
                note
                for note_id, note in sorted(self._notes.items())
                if note.get("session_id") in (None, session_id) and severity_rank(note.get("severity", "")) >= floor
            ][:limit]
            for note in chosen:
                del self._notes[note["id"]]
        return chosen

    def count(self, min_severity: str | None = None) -> int:
        floor = severity_rank(min_severity) if min_severity else 0
        with self._lock:
            return sum(1 for note in self._notes.values() if severity_rank(note.get("severity", "")) >= floor)
