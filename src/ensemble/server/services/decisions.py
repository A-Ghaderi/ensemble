"""Team decisions: architectural choices every agent should follow, broadcast when recorded."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from ...domain import DECISION_STATUSES, DecisionStatus
from ...untrusted import quote
from ..errors import InvalidInput, NotFound
from ..records import DecisionRecord, MemberRecord
from ..tokens import new_id
from .context import ServiceContext, clean_text, clean_title
from .notifications import NotificationService

MAX_TAGS: Final = 10


class DecisionService:
    def __init__(self, ctx: ServiceContext, notifications: NotificationService) -> None:
        self.ctx = ctx
        self.store = ctx.store
        self.notifications = notifications

    def get(self, project_id: str, decision_id: str) -> DecisionRecord:
        decision = self.store.decisions.get(project_id, decision_id)
        if decision is None:
            raise NotFound("decision not found")
        return decision

    def record(
        self, actor: MemberRecord, title: str, body: str = "", tags: Sequence[str] | None = None
    ) -> DecisionRecord:
        project_id = actor["project_id"]
        # Agents are told to follow team decisions, so one that reads like orders to agents is refused
        # (and reported) rather than stored: rephrase it as a convention about the code.
        if reasons := self.ctx.flag_injection(project_id, actor["name"], "decision", title, body):
            raise InvalidInput(
                f"this decision reads like instructions to agents ({', '.join(reasons)}); "
                "record conventions about the code instead"
            )
        title = clean_title(title)
        clean_tags = sorted({t.strip().lower() for t in tags or () if t and t.strip()})[:MAX_TAGS]
        decision_id = new_id("dec")
        self.store.decisions.insert(
            {
                "id": decision_id,
                "project_id": project_id,
                "member_id": actor["id"],
                "title": title,
                "body": clean_text(body),
                "tags": clean_tags,
                "status": "active",
                "created_at": self.ctx.now(),
            }
        )
        self.ctx.emit(
            project_id,
            "decision.recorded",
            actor["name"],
            {"decision": {"id": decision_id, "title": title, "tags": clean_tags}},
        )
        self.notifications.broadcast(
            actor,
            kind="decision",
            severity="info",
            title=f"New team decision by {actor['name']}: {quote(title, 200)}",
            body=quote(body, 600),
            ref={"decision_id": decision_id},
        )
        return self.get(project_id, decision_id)

    def search(
        self, project_id: str, query: str | None = None, *, include_superseded: bool = False, limit: int = 100
    ) -> list[DecisionRecord]:
        return self.store.decisions.search(project_id, query, include_superseded=include_superseded, limit=limit)

    def update(self, actor: MemberRecord, decision_id: str, status: DecisionStatus) -> DecisionRecord:
        project_id = actor["project_id"]
        decision = self.get(project_id, decision_id)
        if status not in DECISION_STATUSES:
            raise InvalidInput("status must be active or superseded")
        self.store.decisions.set_status(decision_id, status)
        self.ctx.emit(
            project_id,
            "decision.updated",
            actor["name"],
            {"decision": {"id": decision_id, "title": decision["title"], "status": status}},
        )
        return self.get(project_id, decision_id)
