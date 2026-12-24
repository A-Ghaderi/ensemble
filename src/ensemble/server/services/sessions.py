"""Agent sessions: registration, presence (heartbeats, idle/expiry) and shutdown."""

from __future__ import annotations

from typing import Any, Final

from ...domain import AGENTS, HOOKED_AGENT, HOOKED_AGENTS, Agent, SessionStatus
from ...humanize import truncate
from ..errors import NotFound
from ..records import MemberRecord, SessionRecord
from ..tokens import new_id
from .context import ServiceContext

FOCUS_LIMIT: Final = 1100


def _focus(text: str | None) -> str | None:
    return truncate(text, FOCUS_LIMIT) if text is not None else None


class SessionService:
    def __init__(self, ctx: ServiceContext) -> None:
        self.ctx = ctx
        self.store = ctx.store

    def get(self, project_id: str, session_id: str) -> SessionRecord:
        session = self.store.sessions.get(project_id, session_id)
        if session is None:
            raise NotFound("session not found")
        return session

    def upsert(
        self,
        actor: MemberRecord,
        *,
        external_id: str | None = None,
        agent: str = HOOKED_AGENT,
        cwd: str | None = None,
        branch: str | None = None,
        head: str | None = None,
        focus: str | None = None,
    ) -> SessionRecord:
        """Register a session, or resume the one with the same *external_id* (e.g. Claude Code's session id)."""
        project_id = actor["project_id"]
        kind: Agent = agent if agent in AGENTS else "other"
        now = self.ctx.now()
        with self.store.transaction():
            existing = self.store.sessions.by_external_id(project_id, actor["id"], external_id) if external_id else None
            if existing is not None:
                session_id = existing["id"]
                values: dict[str, Any] = {"status": "active", "last_seen": now, "ended_at": None}
                given = {"cwd": cwd, "branch": branch, "head": head, "focus": _focus(focus)}
                values.update({k: v for k, v in given.items() if v is not None})
                self.store.sessions.update(session_id, values)
            else:
                session_id = new_id("ses")
                self.store.sessions.insert(
                    {
                        "id": session_id,
                        "project_id": project_id,
                        "member_id": actor["id"],
                        "external_id": external_id,
                        "agent": kind,
                        "cwd": cwd,
                        "branch": branch,
                        "head": head,
                        "focus": _focus(focus),
                        "status": "active",
                        "started_at": now,
                        "last_seen": now,
                    }
                )
        self.ctx.emit(
            project_id,
            "session.resumed" if existing else "session.started",
            actor["name"],
            {"session_id": session_id, "agent": kind, "branch": branch},
        )
        return self.get(project_id, session_id)

    def resolve(self, actor: MemberRecord, cwd: str) -> SessionRecord:
        """The actor's live hook-registered session in *cwd* (how MCP processes find their session)."""
        session = self.store.sessions.latest_live_for_cwd(actor["project_id"], actor["id"], cwd, HOOKED_AGENTS)
        if session is None:
            raise NotFound("no active session for this directory")
        return session

    def heartbeat(
        self,
        actor: MemberRecord,
        session_id: str,
        *,
        status: SessionStatus | None = None,
        focus: str | None = None,
        branch: str | None = None,
    ) -> SessionRecord:
        session = self.ctx.require_own_session(actor, session_id)
        values: dict[str, Any] = {"last_seen": self.ctx.now()}
        if status in ("active", "idle"):
            values["status"] = status
        elif session["status"] != "active":
            values["status"] = "active"
        if focus:
            values["focus"] = _focus(focus)
        if branch:
            values["branch"] = branch
        if session["status"] == "ended":
            values["ended_at"] = None
        self.store.sessions.update(session_id, values)

        project_id = actor["project_id"]
        if focus and values["focus"] != session["focus"]:
            self.ctx.emit(
                project_id, "session.focus", actor["name"], {"session_id": session_id, "focus": values["focus"]}
            )
        elif "status" in values and values["status"] != session["status"]:
            self.ctx.emit(
                project_id, "session.status", actor["name"], {"session_id": session_id, "status": values["status"]}
            )
        return self.get(project_id, session_id)

    def end(self, actor: MemberRecord, session_id: str) -> SessionRecord:
        self.ctx.own_session(actor, session_id)
        released, paused = self._close(session_id)
        self.ctx.emit(
            actor["project_id"],
            "session.ended",
            actor["name"],
            {"session_id": session_id, "released_claims": released, "paused_intents": paused},
        )
        return self.get(actor["project_id"], session_id)

    def sweep(self, project_id: str) -> None:
        """Presence maintenance (cheap; run on reads): silent sessions go idle, then end."""
        settings = self.ctx.settings(project_id)
        now = self.ctx.now()
        self.store.sessions.mark_idle(project_id, now - settings.idle_after)
        for session in self.store.sessions.silent_since(project_id, now - settings.expire_after):
            self._close(session["id"], touch=False)
            self.ctx.emit(project_id, "session.expired", session["member_name"], {"session_id": session["id"]})

    def _close(self, session_id: str, *, touch: bool = True) -> tuple[int, int]:
        """End a session: release its own leases, hand unread notifications to the member's next
        session, and pause its active intents (their claims stay). Returns (released, paused)."""
        now = self.ctx.now()
        values: dict[str, Any] = {"status": "ended", "ended_at": now}
        if touch:
            values["last_seen"] = now
        with self.store.transaction():
            self.store.sessions.update(session_id, values)
            released = self.store.claims.release_session_leases(session_id, now)
            self.store.notifications.detach_undelivered(session_id)
            paused = self.store.intents.pause_active_for_session(session_id, now)
        return released, paused
