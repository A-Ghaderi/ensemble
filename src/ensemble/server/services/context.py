"""What every service shares: storage, the clock, the semantic judge, and small cross-cutting helpers."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from ...domain import LIVE_INTENT_STATUSES, EventType, IntentStatus
from ...humanize import truncate
from ...paths import normalize_path, normalize_pattern
from ...untrusted import suspicious
from ..errors import InvalidInput, NotFound, PermissionDenied
from ..records import ClaimRecord, IntentRecord, JSONObject, MemberRecord, SessionRecord
from ..semantic import Judge
from ..settings import ProjectSettings
from ..storage import Store

Clock = Callable[[], float]
Runner = Callable[[Callable[[], None]], None]
Scheduler = Callable[[float, Callable[[], None]], None]
"""Runs a task off the request path (a thread pool on the server; inline in tests)."""

MAX_SYMBOLS_PER_CHECK = 20
MAX_PATTERNS = 50
MAX_SYMBOLS = 50
MAX_SIGNATURES = 30
SIGNATURE_LIMIT = 200
TITLE_LIMIT = 200
TEXT_LIMIT = 4000

log = logging.getLogger("ensemble.server")


@dataclass(frozen=True)
class ServiceContext:
    store: Store
    clock: Clock
    judge: Judge
    background: Runner
    later: Scheduler
    """Run a task in the background after a delay (seconds)."""

    def now(self) -> float:
        return self.clock()

    # ------------------------------------------------------------------ lookups

    def settings(self, project_id: str) -> ProjectSettings:
        project = self.store.projects.get(project_id)
        if project is None:
            raise NotFound("project not found")
        return ProjectSettings.from_stored(project["settings"])

    def own_session(self, actor: MemberRecord, session_id: str | None) -> SessionRecord | None:
        """The actor's session *session_id* (``None`` when not given); refuses other members' sessions."""
        if not session_id:
            return None
        session = self.store.sessions.get(actor["project_id"], session_id)
        if session is None:
            raise NotFound("session not found")
        if session["member_id"] != actor["id"]:
            raise PermissionDenied("session belongs to another member")
        return session

    def require_own_session(self, actor: MemberRecord, session_id: str) -> SessionRecord:
        """Like :meth:`own_session`, for operations that only make sense within a session."""
        session = self.own_session(actor, session_id)
        if session is None:
            raise InvalidInput("session_id required")
        return session

    def own_sessions_elsewhere(self, project_id: str, member_id: str, session_id: str | None) -> set[str] | None:
        """The member's other sessions that should hear about this session's work: live ones in another
        checkout. Not one that has ended (its unread notices pass to the member's next session, often the
        very one working), nor one in the same checkout (the files on disk are already the other
        session's, and its work is this one's). ``None``: no session, nothing to filter."""
        if not session_id:
            return None
        mine = self.store.sessions.get(project_id, session_id)
        here = mine["cwd"] if mine else None
        return {
            s["id"]
            for s in self.store.sessions.live(project_id)
            if s["member_id"] == member_id and s["id"] != session_id and (not here or s["cwd"] != here)
        }

    def active_claims(self, project_id: str) -> list[ClaimRecord]:
        return self.store.claims.active(project_id, self.now())

    def intents_with_status(
        self, project_id: str, statuses: Sequence[IntentStatus] = LIVE_INTENT_STATUSES
    ) -> list[IntentRecord]:
        return self.store.intents.with_status(project_id, statuses)

    def declared_intents(self, project_id: str) -> list[IntentRecord]:
        """Live intents someone declared. Inferred ones add nothing to file-level checks: the edits they
        come from already count there."""
        return [i for i in self.intents_with_status(project_id) if not i["implicit"]]

    # ------------------------------------------------------------------ events

    def emit(self, project_id: str, type: EventType, actor: str | None, payload: JSONObject) -> int:
        """Append to the project's event log (the dashboard's live feed)."""
        return self.store.events.append(project_id, type, actor, payload, self.now())

    def flag_injection(self, project_id: str, actor: str, where: str, *texts: str | None) -> tuple[str, ...]:
        """Report text that looks written to steer agents to the humans watching the dashboard.

        Returns the reasons (empty when nothing was flagged). The text itself is not logged.
        """
        reasons = tuple(sorted({r for text in texts for r in suspicious(text)}))
        if reasons:
            log.warning("possible prompt injection by %s in %s (%s)", actor, where, ", ".join(reasons))
            self.emit(project_id, "safety.flagged", actor, {"where": where, "reasons": list(reasons)})
        return reasons


# --------------------------------------------------------------------------- input cleaning


def require_path(raw: str) -> str:
    path = normalize_path(raw)
    if not path:
        raise InvalidInput("path required")
    return path


def clean_title(raw: str | None) -> str:
    title = truncate(raw, TITLE_LIMIT)
    if not title:
        raise InvalidInput("title required")
    return title


def clean_text(raw: str | None, limit: int = TEXT_LIMIT) -> str:
    return truncate(raw, limit)


def clean_patterns(raw: Sequence[str] | None, limit: int = MAX_PATTERNS) -> list[str]:
    """Normalized, de-duplicated, sorted path patterns."""
    return sorted({normalize_pattern(p) for p in raw or () if p and p.strip()})[:limit]


def clean_symbols(raw: Sequence[str] | None, limit: int = MAX_SYMBOLS) -> list[str]:
    return [s.strip() for s in raw or () if s and s.strip()][:limit]


# --------------------------------------------------------------------------- event payloads


def clean_signatures(raw: Sequence[str] | None, limit: int = MAX_SIGNATURES) -> list[str]:
    return [" ".join(s.split())[:SIGNATURE_LIMIT] for s in raw or () if s and s.strip()][:limit]


def intent_summary(intent: IntentRecord) -> JSONObject:
    return {
        "id": intent["id"],
        "title": intent["title"],
        "status": intent["status"],
        "scope": intent["scope"][:10],
        "member": intent["member_name"],
        "session_id": intent["session_id"],
        "implicit": intent.get("implicit", False),
    }


def claim_summary(claim: ClaimRecord) -> JSONObject:
    return {
        "id": claim["id"],
        "pattern": claim["pattern"],
        "symbol": claim["symbol"],
        "mode": claim["mode"],
        "source": claim["source"],
        "member": claim["member_name"],
        "expires_at": claim["expires_at"],
    }
