"""Intents: declared pieces of work ("what I'm about to do, where"), checked for overlap up front."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from ...domain import (
    CLOSED_INTENT_STATUSES,
    INTENT_CLAIM_MODES,
    INTENT_STATUSES,
    LIVE_INTENT_STATUSES,
    EventType,
    IntentClaimMode,
    IntentStatus,
    Severity,
    severity_rank,
)
from ...humanize import truncate
from ...untrusted import code, quote
from ..conflicts import intent_overlaps
from ..errors import Conflict, InvalidInput, NotFound, PermissionDenied
from ..records import (
    ClaimConflict,
    ClaimRecord,
    DeclareIntentResult,
    IntentOverlap,
    IntentRecord,
    MemberRecord,
    UpdateIntentResult,
)
from ..semantic import SemanticOverlap
from ..tokens import new_id
from .claims import ClaimService
from .context import (
    TEXT_LIMIT,
    ServiceContext,
    clean_patterns,
    clean_symbols,
    clean_text,
    clean_title,
    intent_summary,
)
from .notifications import NotificationService

log = logging.getLogger("ensemble.intents")

LIST_LIMIT = 200


class IntentService:
    def __init__(self, ctx: ServiceContext, claims: ClaimService, notifications: NotificationService) -> None:
        self.ctx = ctx
        self.store = ctx.store
        self.claims = claims
        self.notifications = notifications

    # ------------------------------------------------------------------ reads

    def get(self, project_id: str, intent_id: str) -> IntentRecord:
        intent = self.store.intents.get(project_id, intent_id)
        if intent is None:
            raise NotFound("intent not found")
        return intent

    def by_status(self, project_id: str, status: str | None = None) -> list[IntentRecord]:
        """Intents with the given comma-separated statuses, or the most recent ones of any status."""
        if status:
            wanted = [s for s in INTENT_STATUSES if s in status.split(",")]
            return self.ctx.intents_with_status(project_id, wanted or ("active",))
        return self.store.intents.recent(project_id, LIST_LIMIT)

    # ------------------------------------------------------------------ writes

    def declare(
        self,
        actor: MemberRecord,
        *,
        title: str,
        description: str = "",
        scope: Sequence[str] | None = None,
        symbols: Sequence[str] | None = None,
        claim_mode: IntentClaimMode = "none",
        session_id: str | None = None,
    ) -> DeclareIntentResult:
        """Record planned work, report what it overlaps, tell the people affected, and optionally claim its scope."""
        project_id = actor["project_id"]
        self.ctx.own_session(actor, session_id)
        self.ctx.flag_injection(project_id, actor["name"], "intent", title, description)
        title = clean_title(title)
        if claim_mode not in INTENT_CLAIM_MODES:
            raise InvalidInput("claim_mode must be none, soft or exclusive")
        patterns = clean_patterns(scope)
        now = self.ctx.now()
        intent_id = new_id("int")
        self.store.intents.insert(
            {
                "id": intent_id,
                "project_id": project_id,
                "member_id": actor["id"],
                "session_id": session_id,
                "title": title,
                "description": clean_text(description),
                "scope": patterns,
                "symbols": clean_symbols(symbols),
                "status": "active",
                "created_at": now,
                "updated_at": now,
            }
        )
        intent = self.get(project_id, intent_id)
        overlaps = self._overlaps(intent)

        claims: list[ClaimRecord] = []
        claim_conflicts: list[ClaimConflict] = []
        if claim_mode != "none" and patterns:
            try:
                taken = self.claims.create(
                    actor,
                    patterns=patterns,
                    mode=claim_mode,
                    reason=title,
                    session_id=session_id,
                    intent_id=intent_id,
                    ttl_minutes=self.ctx.settings(project_id).intent_claim_ttl / 60,
                )
                claims, claim_conflicts = taken["claims"], taken["conflicts"]
            except (Conflict, InvalidInput) as refused:  # the intent stands; report why its claim didn't
                claim_conflicts = [{"severity": "block", "message": refused.detail, "refused": True}]

        self._notify_overlaps(actor, intent, overlaps)
        self.ctx.emit(
            project_id, "intent.declared", actor["name"], {"intent": intent_summary(intent), "overlaps": len(overlaps)}
        )
        return {"intent": intent, "overlaps": overlaps, "claims": claims, "claim_conflicts": claim_conflicts}

    def update(
        self,
        actor: MemberRecord,
        intent_id: str,
        *,
        title: str | None = None,
        description: str | None = None,
        scope: Sequence[str] | None = None,
        symbols: Sequence[str] | None = None,
        status: IntentStatus | None = None,
        handoff_note: str | None = None,
        session_id: str | None = None,
    ) -> UpdateIntentResult:
        """Change an intent (owner or admin). Closing it releases its claims and shares any handoff note."""
        project_id = actor["project_id"]
        intent = self.get(project_id, intent_id)
        if intent["member_id"] != actor["id"] and actor["role"] != "admin":
            raise PermissionDenied("only the owner (or an admin) can update this intent")
        self.ctx.flag_injection(project_id, actor["name"], "intent", title, description, handoff_note)
        values: dict[str, Any] = {}
        if title:
            values["title"] = truncate(title, 200)
        if description is not None:
            values["description"] = clean_text(description)
        if scope is not None:
            values["scope"] = clean_patterns(scope)
        if symbols is not None:
            values["symbols"] = clean_symbols(symbols)
        if handoff_note is not None:
            values["handoff_note"] = clean_text(handoff_note, TEXT_LIMIT)
        if status is not None:
            if status not in INTENT_STATUSES:
                raise InvalidInput(f"status must be one of {', '.join(INTENT_STATUSES)}")
            values["status"] = status
        if session_id:
            self.ctx.own_session(actor, session_id)
            values["session_id"] = session_id
        if not values:
            return {"intent": intent, "overlaps": []}

        now = self.ctx.now()
        closing = status in CLOSED_INTENT_STATUSES
        with self.store.transaction():
            self.store.intents.update(intent_id, {**values, "updated_at": now})
            if closing:
                self.store.claims.release_for_intent(intent_id, now)
        intent = self.get(project_id, intent_id)

        overlaps: list[IntentOverlap] = []
        reshaped = bool({"scope", "symbols", "description"} & values.keys())
        if intent["status"] in LIVE_INTENT_STATUSES and reshaped:
            overlaps = self._overlaps(intent)
            self._notify_overlaps(actor, intent, overlaps)

        if closing:
            event: EventType = "intent.completed" if status == "done" else "intent.abandoned"
            self.ctx.emit(
                project_id,
                event,
                actor["name"],
                {"intent": intent_summary(intent), "handoff_note": intent["handoff_note"]},
            )
            if intent["handoff_note"]:
                self.notifications.broadcast(
                    actor,
                    kind="handoff",
                    severity="info",
                    title=f"{actor['name']} finished {quote(intent['title'], 160)}",
                    body=quote(intent["handoff_note"], 1000),
                    ref={"intent_id": intent_id},
                )
        else:
            self.ctx.emit(
                project_id,
                "intent.updated",
                actor["name"],
                {"intent": intent_summary(intent), "changes": sorted(values)},
            )
        return {"intent": intent, "overlaps": overlaps}

    # ------------------------------------------------------------------ overlap

    def _overlaps(self, intent: IntentRecord) -> list[IntentOverlap]:
        """Structural overlaps, plus semantic ones among intents that don't overlap structurally."""
        project_id = intent["project_id"]
        others = [o for o in self.ctx.intents_with_status(project_id) if o["id"] != intent["id"]]
        found = intent_overlaps(intent=intent, others=others, claims=self.ctx.active_claims(project_id))
        structural = {f.get("intent_id") for f in found}
        own_session = intent["session_id"]
        candidates = [
            o for o in others if o["id"] not in structural and not (own_session and o["session_id"] == own_session)
        ]
        by_id = {o["id"]: o for o in candidates}
        for verdict in self._judge(intent, candidates):
            other = by_id.get(verdict["intent_id"])
            if other is None:
                continue
            found.append(
                {
                    "kind": "semantic",
                    "severity": verdict["severity"],
                    "member": other["member_name"],
                    "member_id": other["member_id"],
                    "session_id": other["session_id"],
                    "intent_id": other["id"],
                    "title": other["title"],
                    "source": verdict["source"],
                    "message": (
                        f'May conflict with {other["member_name"]}\'s "{other["title"]}": {verdict["reason"]}'
                    ).strip(),
                }
            )
        found.sort(key=lambda f: -severity_rank(f["severity"]))
        return found

    def _judge(self, intent: IntentRecord, candidates: list[IntentRecord]) -> list[SemanticOverlap]:
        if not candidates:
            return []
        try:
            return list(self.ctx.judge(intent, candidates))
        except Exception:  # a judge must never break the write path
            log.exception("semantic judge raised; ignoring semantic overlaps")
            return []

    def _notify_overlaps(self, actor: MemberRecord, intent: IntentRecord, overlaps: list[IntentOverlap]) -> None:
        """One notification per affected (member, session), led by the most severe overlap."""
        grouped: dict[tuple[str, str | None], list[IntentOverlap]] = {}
        for overlap in overlaps:
            if overlap["member_id"] == actor["id"] and overlap["session_id"] == intent["session_id"]:
                continue
            grouped.setdefault((overlap["member_id"], overlap["session_id"]), []).append(overlap)

        for (member_id, session_id), items in grouped.items():
            top = max(items, key=lambda o: severity_rank(o["severity"]))
            severity: Severity = "high" if top["severity"] == "block" else top["severity"]
            who = "Your other agent session" if member_id == actor["id"] else actor["name"]
            body = quote(intent["description"], 400)
            if intent["scope"]:
                body += f"\nScope: {', '.join(code(p) for p in intent['scope'][:6])}"
            shared = sorted(
                {p for o in items for p in o.get("patterns") or ([o["pattern"]] if o.get("pattern") else [])}
            )
            if shared:
                body += f"\nOverlapping area: {', '.join(code(p) for p in shared[:5])}"
            if any(o["kind"] == "semantic" for o in items):
                body += "\nPossible semantic overlap with your work — coordinate via send_message."
            self.notifications.notify(
                actor["project_id"],
                member_id=member_id,
                session_id=session_id,
                kind="intent_overlap",
                severity=severity,
                title=f"{who} started {quote(intent['title'], 160)}, which overlaps your work",
                body=body.strip(),
                ref={
                    "intent_id": intent["id"],
                    "by": actor["name"],
                    "overlaps": [o.get("intent_id") or o.get("claim_id") for o in items],
                },
                dedupe=f"overlap:{intent['id']}:{member_id}:{session_id}",
            )
