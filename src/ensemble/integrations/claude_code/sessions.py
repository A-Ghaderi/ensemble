"""Claude session id → Ensemble session id, cached in small files under the config home.

Kept apart from :mod:`.hooks` so the daemon fast path (:mod:`.entry`) can find the session without
importing the HTTP client.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import time
from typing import Final

from ...client.config import Config, config_home

SESSION_CACHE_TTL: Final = 7 * 24 * 3600


class SessionCache:
    """Maps one Claude session to its Ensemble session id, in a small file under the config home."""

    def __init__(self, cfg: Config, claude_session: str) -> None:
        self.claude_session = claude_session
        self.project_id = cfg.project_id
        self.path: str | None = None
        if claude_session:
            key = f"{cfg.server}|{cfg.project_id}|{claude_session}"
            digest = hashlib.sha1(key.encode()).hexdigest()  # noqa: S324 (a file name, not security)
            self.path = os.path.join(self.directory(), digest + ".json")

    @staticmethod
    def directory() -> str:
        return os.path.join(config_home(), "sessions")

    def _entry(self) -> dict[str, object]:
        if not self.path:
            return {}
        try:
            with open(self.path, encoding="utf-8") as f:
                entry = json.load(f)
        except (OSError, ValueError):
            return {}
        return entry if isinstance(entry, dict) else {}

    def load(self) -> str | None:
        session_id = self._entry().get("session_id")
        return session_id if isinstance(session_id, str) and session_id else None

    def held(self, path: str) -> bool:
        """Whether an edit to *path* was already held back once in this session (see hooks.holds)."""
        held = self._entry().get("held")
        return isinstance(held, list) and path in held

    def mark_held(self, path: str) -> None:
        entry = self._entry()
        session_id = entry.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            return
        held = entry.get("held")
        paths = [p for p in held if isinstance(p, str)] if isinstance(held, list) else []
        self.store(session_id, held=[*paths, path][-200:])

    def store(self, session_id: str, *, held: list[str] | None = None) -> None:
        if not self.path:
            return
        entry: dict[str, object] = {
            "session_id": session_id,
            "claude_session_id": self.claude_session,
            "project_id": self.project_id,
            "at": time.time(),
        }
        if held:
            entry["held"] = held
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = f"{self.path}.{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(entry, f)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def drop(self) -> None:
        if self.path:
            with contextlib.suppress(OSError):
                os.remove(self.path)

    @classmethod
    def prune(cls) -> None:
        """Remove mappings untouched for :data:`SESSION_CACHE_TTL` (sessions that never sent SessionEnd)."""
        directory = cls.directory()
        cutoff = time.time() - SESSION_CACHE_TTL
        try:
            for name in os.listdir(directory):
                path = os.path.join(directory, name)
                if os.path.getmtime(path) < cutoff:
                    os.remove(path)
        except OSError:
            pass
