"""Notifications (what an agent is told on its next prompt) and direct messages between members."""

from __future__ import annotations

import logging
from collections.abc import Callable

from ...domain import BROADCAST_RECIPIENT, WORKSPACE_SESSION_PREFIX, NotificationKind, Severity
from ...humanize import truncate
from ...untrusted import quote
from ..errors import InvalidInput, NotFound
from ..records import AckResult, JSONObject, MemberRecord, MessageResult, NotificationRecord
from .context import TEXT_LIMIT, ServiceContext

log = logging.getLogger("ensemble.notifications")

MAX_PENDING = 200
_BROADCAST_ALIASES = frozenset({BROADCAST_RECIPIENT, "@all", "*"})


NotifyHook = Callable[[str, str, str, Severity, str, str, JSONObject], None]
NotifyFilter = Callable[[str, str, str, Severity, JSONObject], bool]


class NotificationService:
    def __init__(self, ctx: ServiceContext) -> None:
        self.ctx = ctx
        self.store = ctx.store
        self.on_notify: NotifyHook | None = None
        """Told of every notification queued (team alerts)."""
        self.wanted: NotifyFilter | None = None
        """Whether the recipient wants a notification (mutes, auto-quiet); team alerts still hear of it."""

    def notify(
        self,
        project_id: str,
        *,
        member_id: str,
        kind: NotificationKind,
        severity: Severity,
        title: str,
        body: str = "",
        ref: JSONObject,
        session_id: str | None = None,
        dedupe: str | None = None,
        dedupe_window: float | None = None,
    ) -> bool:
        """Queue a notification; returns ``False`` if an identical one (same *dedupe* key) is recent
        (within the project's dedupe window, or *dedupe_window* seconds when given).

        It targets *session_id* only while that session is live; otherwise the member's next
        session to poll receives it.
        """
        now = self.ctx.now()
        if dedupe:
            window = self.ctx.settings(project_id).dedupe_window if dedupe_window is None else dedupe_window
            if self.store.notifications.exists_since(project_id, member_id, dedupe, now - window):
                return False
        if self.wanted is not None and not self.wanted(project_id, member_id, kind, severity, ref):
            self._alert(project_id, member_id, kind, severity, title, body, ref)
            return False
        if session_id and not self._reads_inbox(project_id, session_id):
            session_id = None
        self.store.notifications.insert(
            project_id=project_id,
            member_id=member_id,
            session_id=session_id,
            kind=kind,
            severity=severity,
            title=title,
            body=body,
            ref=ref,
            dedupe_key=dedupe,
            created_at=now,
        )
        self._alert(project_id, member_id, kind, severity, title, body, ref)
        return True

    def _reads_inbox(self, project_id: str, session_id: str) -> bool:
        """Whether a notice for *session_id* will be seen there: the session is live and an agent's. Edits
        made in the person's editor are recorded on a workspace session nobody reads, so a notice about
        them goes to the person, and their agents see it."""
        if not self.store.sessions.is_live(session_id):
            return False
        session = self.store.sessions.get(project_id, session_id)
        return session is not None and not (session["external_id"] or "").startswith(WORKSPACE_SESSION_PREFIX)

    def _alert(
        self,
        project_id: str,
        member_id: str,
        kind: NotificationKind,
        severity: Severity,
        title: str,
        body: str,
        ref: JSONObject,
    ) -> None:
        if self.on_notify is not None:
            try:
                self.on_notify(project_id, member_id, kind, severity, title, body, ref)
            except Exception:  # alerts must never break the write path
                log.exception("alert hook failed")

    def broadcast(
        self, actor: MemberRecord, *, kind: NotificationKind, severity: Severity, title: str, body: str, ref: JSONObject
    ) -> int:
        """Notify every member of the actor's project except the actor."""
        recipients = [m for m in self.store.members.in_project(actor["project_id"]) if m["id"] != actor["id"]]
        for member in recipients:
            self.notify(
                actor["project_id"],
                member_id=member["id"],
                kind=kind,
                severity=severity,
                title=title,
                body=body,
                ref=ref,
            )
        return len(recipients)

    def pending(
        self,
        actor: MemberRecord,
        session_id: str | None = None,
        *,
        mark_delivered: bool = False,
        include_delivered: bool = False,
        limit: int = 50,
    ) -> list[NotificationRecord]:
        """Unacknowledged notifications for the actor (oldest first), optionally marking them delivered."""
        self.ctx.own_session(actor, session_id)
        rows = self.store.notifications.unacked(
            actor["project_id"],
            actor["id"],
            session_id=session_id,
            include_delivered=include_delivered,
            limit=max(1, min(limit, MAX_PENDING)),
        )
        if mark_delivered:
            self.mark_delivered(actor, [n["id"] for n in rows if n["delivered_at"] is None])
        return rows

    def mark_delivered(self, actor: MemberRecord, ids: list[int]) -> int:
        """Record that the actor's agent has been shown these notifications (they stop being "new")."""
        return self.store.notifications.mark_delivered(actor["project_id"], actor["id"], ids, self.ctx.now())

    def created_after(self, actor: MemberRecord, after_id: int, limit: int = MAX_PENDING) -> list[NotificationRecord]:
        """For live inbox streams: the actor's unacknowledged notifications newer than *after_id*."""
        return self.store.notifications.created_after(actor["project_id"], actor["id"], after_id, limit)

    def read_since(self, actor: MemberRecord, since: float) -> list[int]:
        """For live inbox streams: ids that became delivered or acknowledged at or after *since*."""
        return self.store.notifications.read_since(actor["project_id"], actor["id"], since)

    def last_id(self, actor: MemberRecord) -> int:
        return self.store.notifications.last_id(actor["project_id"], actor["id"])

    def ack(self, actor: MemberRecord, ids: list[int]) -> AckResult:
        return {"acked": self.store.notifications.ack(actor["project_id"], actor["id"], ids, self.ctx.now())}

    def send_message(self, actor: MemberRecord, to: str, body: str, session_id: str | None = None) -> MessageResult:
        """Message one member by name, or everyone with ``all``."""
        text = truncate(body, TEXT_LIMIT, marker="")
        if not text:
            raise InvalidInput("message body required")
        project_id = actor["project_id"]
        self.ctx.flag_injection(project_id, actor["name"], "message", text)  # still delivered, marked as flagged
        to_all = to.strip().lower() in _BROADCAST_ALIASES
        if to_all:
            recipients = [m for m in self.store.members.in_project(project_id) if m["id"] != actor["id"]]
        else:
            name = to.strip().lstrip("@")
            member = self.store.members.by_name(project_id, name)
            if member is None:
                raise NotFound(f"no member named '{name}'")
            recipients = [member]
        ref: JSONObject = {"from": actor["name"], "from_session": session_id, "broadcast": len(recipients) > 1}
        for member in recipients:
            self.notify(
                project_id,
                member_id=member["id"],
                kind="message",
                severity="info",
                title=f"Message from {actor['name']}",
                body=quote(text, TEXT_LIMIT),
                ref=ref,
            )
        recipient = BROADCAST_RECIPIENT if to_all or len(recipients) > 1 else recipients[0]["name"]
        self.ctx.emit(project_id, "message", actor["name"], {"to": recipient, "body": text[:500]})
        return {"notifications": len(recipients)}
