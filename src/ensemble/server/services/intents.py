"""Intents: declared pieces of work ("what I'm about to do, where"), checked for overlap up front."""

from __future__ import annotations

import logging
import re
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
from ...humanize import one_line, truncate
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
    SessionRecord,
    UpdateIntentResult,
)
from ..semantic import SemanticOverlap, is_slow
from ..tokens import new_id
from .claims import ClaimService
from .context import (
    MAX_SIGNATURES,
    MAX_SYMBOLS,
    TEXT_LIMIT,
    ServiceContext,
    clean_patterns,
    clean_signatures,
    clean_symbols,
    clean_text,
    clean_title,
    intent_summary,
)
from .notifications import NotificationService

log = logging.getLogger("ensemble.intents")

LIST_LIMIT = 200
RECENT_DONE = 2 * 3600.0
"""Finished intents this recent are still compared with new work: duplicating landed code is waste too."""
IMPLICIT_SCOPE = 20
"""Files an inferred intent lists at most (the first ones its session edited)."""
REJUDGE_AFTER = 30.0
"""An intent that keeps changing is judged again at most this often."""


class IntentService:
    def __init__(self, ctx: ServiceContext, claims: ClaimService, notifications: NotificationService) -> None:
        self.ctx = ctx
        self.store = ctx.store
        self.claims = claims
        self.notifications = notifications
        self._judged: dict[str, tuple[tuple[Any, ...], float]] = {}  # intent id -> (what was judged, when)
        self._pending: set[str] = set()  # intents with a re-judgement scheduled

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
                "signatures": self._session_signatures(project_id, session_id),
            }
        )
        if session_id:
            self.store.intents.delete_implicit(session_id)  # the declared intent replaces the inferred one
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
        self._judge_later(actor, intent, overlaps)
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
            self._judge_later(actor, intent, overlaps)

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

    # ------------------------------------------------------------------ inferred intents

    def track_focus(self, actor: MemberRecord, session: SessionRecord) -> None:
        """A session's prompt, before it has edited anything: with a model judge, its inferred intent starts
        now, so teammates' overlapping work (the same bug reported twice in other words) is found before
        any code is written, not at the first edit. Without one, nothing: a prompt's words alone would make
        the word-matching judge cry wolf. A declared intent, or an inferred one with this focus, is left
        alone; a new prompt updates the inferred one (track_edit does the same at the next edit)."""
        focus = clean_text(session["focus"] or "")
        if not focus or session["status"] == "ended" or not is_slow(self.ctx.judge):
            return
        project_id, session_id = actor["project_id"], session["id"]
        live = [i for i in self.ctx.intents_with_status(project_id) if i["session_id"] == session_id]
        if any(not i["implicit"] for i in live):
            return
        now = self.ctx.now()
        inferred = next((i for i in live if i["implicit"]), None)
        if inferred is None:
            intent_id = new_id("int")
            self.store.intents.insert(
                {
                    "id": intent_id,
                    "project_id": project_id,
                    "member_id": actor["id"],
                    "session_id": session_id,
                    "title": task_title(session["focus"] or ""),
                    "description": focus,
                    "scope": [],
                    "symbols": [],
                    "signatures": [],
                    "status": "active",
                    "implicit": 1,
                    "created_at": now,
                    "updated_at": now,
                }
            )
            intent = self.get(project_id, intent_id)
            self.ctx.emit(
                project_id, "intent.declared", actor["name"], {"intent": intent_summary(intent), "overlaps": 0}
            )
            self._rejudge(actor, intent)
            return
        if inferred["description"] == focus:
            return
        title = inferred_title(session["focus"] or "", inferred["scope"], inferred["symbols"])
        if not inferred["scope"]:
            title = task_title(session["focus"] or "")
        self.store.intents.update(inferred["id"], {"description": focus, "title": title, "updated_at": now})
        self._rejudge(actor, self.get(project_id, inferred["id"]))

    def track_edit(
        self,
        actor: MemberRecord,
        session: SessionRecord,
        path: str,
        symbols: Sequence[str],
        signatures: Sequence[str] | None = None,
    ) -> None:
        """An agent's edit. Without a declared intent its session gets an inferred one (its prompt, the
        files and definitions it touched), so the judge compares this work with everyone else's anyway.
        Later edits widen it, and it is judged again as it drifts."""
        project_id, session_id = actor["project_id"], session["id"]
        live = [i for i in self.ctx.intents_with_status(project_id) if i["session_id"] == session_id]
        written = clean_signatures(signatures)
        declared = next((i for i in live if not i["implicit"]), None)
        if declared is not None:  # what it really writes tells the judge more than its plan did
            merged = _merge(declared["signatures"], written, MAX_SIGNATURES)
            if merged != declared["signatures"]:
                self.store.intents.update(declared["id"], {"signatures": merged})
                declared = self.get(project_id, declared["id"])
            self._rejudge(actor, declared)  # also a drift that came too soon after the last verdict
            return
        now = self.ctx.now()
        focus = session["focus"] or ""
        inferred = next((i for i in live if i["implicit"]), None)
        if inferred is None:
            title = inferred_title(focus, [path], clean_symbols(symbols))
            intent_id = new_id("int")
            self.store.intents.insert(
                {
                    "id": intent_id,
                    "project_id": project_id,
                    "member_id": actor["id"],
                    "session_id": session_id,
                    "title": title,
                    "description": clean_text(focus),
                    "scope": [path],
                    "symbols": clean_symbols(symbols),
                    "signatures": written,
                    "status": "active",
                    "implicit": 1,
                    "created_at": now,
                    "updated_at": now,
                }
            )
            intent = self.get(project_id, intent_id)
            self.ctx.emit(
                project_id, "intent.declared", actor["name"], {"intent": intent_summary(intent), "overlaps": 0}
            )
            self._rejudge(actor, intent)
            return
        values: dict[str, Any] = {}
        scope = _merge(inferred["scope"], [path], IMPLICIT_SCOPE)
        if scope != inferred["scope"]:
            values["scope"] = scope
        merged_symbols = _merge(inferred["symbols"], clean_symbols(symbols), MAX_SYMBOLS)
        if merged_symbols != inferred["symbols"]:
            values["symbols"] = merged_symbols
        merged = _merge(inferred["signatures"], written, MAX_SIGNATURES)
        if merged != inferred["signatures"]:
            values["signatures"] = merged
        if focus and clean_text(focus) != inferred["description"]:  # a new prompt: the work may have moved on
            values["description"] = clean_text(focus)
        title = inferred_title(
            focus, values.get("scope", inferred["scope"]), values.get("symbols", inferred["symbols"])
        )
        if title != inferred["title"]:
            values["title"] = title
        if values:
            self.store.intents.update(inferred["id"], {**values, "updated_at": now})
            inferred = self.get(project_id, inferred["id"])
        self._rejudge(actor, inferred)  # also a drift that came too soon after the last verdict

    def _rejudge(self, actor: MemberRecord, intent: IntentRecord) -> None:
        """Judge an intent that changed, at most every :data:`REJUDGE_AFTER` seconds. Only a model judge:
        a prompt's words alone would make the lexical one cry wolf."""
        if not is_slow(self.ctx.judge):
            return
        shape = (intent["title"], intent["description"], tuple(intent["scope"]), tuple(intent["signatures"]))
        last = self._judged.get(intent["id"])
        now = self.ctx.now()
        if last is None and intent["implicit"] is False:
            last = (shape, now)  # declare has just judged it
            self._judged[intent["id"]] = last
        if last is not None and last[0] == shape:
            return
        if last is not None and now - last[1] < REJUDGE_AFTER:  # judged a moment ago: once more when allowed
            if intent["id"] not in self._pending:
                self._pending.add(intent["id"])
                self.ctx.later(last[1] + REJUDGE_AFTER - now, lambda: self._rejudge_latest(actor, intent))
            return
        if len(self._judged) > 10_000:
            self._judged.clear()  # only a cooldown: forgetting it costs one early verdict
        self._judged[intent["id"]] = (shape, now)
        self._judge_later(actor, intent, [])

    def _rejudge_latest(self, actor: MemberRecord, intent: IntentRecord) -> None:
        self._pending.discard(intent["id"])
        current = self.store.intents.get(intent["project_id"], intent["id"])
        if current is not None and current["status"] in LIVE_INTENT_STATUSES:
            self._rejudge(actor, current)

    def _session_signatures(self, project_id: str, session_id: str | None) -> list[str]:
        """What the session already wrote before declaring (kept from its inferred intent)."""
        if not session_id:
            return []
        for intent in self.ctx.intents_with_status(project_id):
            if intent["session_id"] == session_id and intent["implicit"]:
                return intent["signatures"]
        return []

    # ------------------------------------------------------------------ overlap

    def _overlaps(self, intent: IntentRecord) -> list[IntentOverlap]:
        """Structural overlaps, plus semantic ones when the judge is fast (a slow one runs later)."""
        project_id = intent["project_id"]
        others = [o for o in self.ctx.intents_with_status(project_id) if o["id"] != intent["id"]]
        declared = [o for o in others if not o["implicit"]]  # an inferred intent's files are covered by edit leases
        found = intent_overlaps(intent=intent, others=declared, claims=self.ctx.active_claims(project_id))
        if not is_slow(self.ctx.judge):
            found += self._semantic(intent, others + self._recently_done(intent), {f.get("intent_id") for f in found})
        found.sort(key=lambda f: -severity_rank(f["severity"]))
        return found

    def _semantic(
        self, intent: IntentRecord, others: list[IntentRecord], structural: set[str | None]
    ) -> list[IntentOverlap]:
        # The judge sees every teammate's intent, not only those without a file overlap: duplicated work
        # (two people writing the same helper) often shares files too, and one call covers them all.
        own_session = intent["session_id"]
        candidates = [o for o in others if not (own_session and o["session_id"] == own_session)]
        if any(o["member_id"] == intent["member_id"] for o in candidates):
            # the person's own earlier session, or another in the same checkout, is not a duplicate of
            # this work: it is this work (a restarted agent picking its task back up)
            elsewhere = self.ctx.own_sessions_elsewhere(intent["project_id"], intent["member_id"], own_session)
            if elsewhere is not None:
                candidates = [
                    o for o in candidates if o["member_id"] != intent["member_id"] or o["session_id"] in elsewhere
                ]
        by_id = {o["id"]: o for o in candidates}
        found: list[IntentOverlap] = []
        for verdict in self._judge(intent, candidates):
            other = by_id.get(verdict["intent_id"])
            if other is None:
                continue
            if other["id"] in structural and verdict["source"] == "lexical":
                continue  # a shared word adds nothing to a known file overlap; a model's reading can
            landed = other["status"] == "done"
            if (landed or other["implicit"] or intent["implicit"]) and verdict["source"] == "lexical":
                continue  # landed or inferred work is compared only by a model: shared words are not enough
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
                    "reason": verdict["reason"],
                    "landed": landed,
                    "message": (
                        f'Already landed: {other["member_name"]}\'s "{other["title"]}": {verdict["reason"]} '
                        "Reuse it rather than writing it again."
                        if landed
                        else f'May conflict with {other["member_name"]}\'s "{other["title"]}": {verdict["reason"]}'
                    ).strip(),
                }
            )
        return found

    def _recently_done(self, intent: IntentRecord) -> list[IntentRecord]:
        since = self.ctx.now() - RECENT_DONE
        done = self.ctx.intents_with_status(intent["project_id"], ("done",))
        return [o for o in done if o["updated_at"] >= since and o["id"] != intent["id"]]

    def _judge_later(self, actor: MemberRecord, intent: IntentRecord, structural: list[IntentOverlap]) -> None:
        """With a model judge: ask it off the request path, then tell both sides what it found."""
        if not is_slow(self.ctx.judge):
            return
        known = {f.get("intent_id") for f in structural}
        project_id, intent_id = intent["project_id"], intent["id"]

        def task() -> None:
            current = self.store.intents.get(project_id, intent_id)
            if current is None or current["status"] not in LIVE_INTENT_STATUSES:
                return
            live = [o for o in self.ctx.intents_with_status(project_id) if o["id"] != intent_id]
            semantic = self._semantic(current, live + self._recently_done(current), known)
            if not semantic:
                return
            self._notify_overlaps(actor, current, semantic, dedupe_prefix="semantic")
            self._notify_author(actor, current, semantic)

        self.ctx.background(task)

    def _notify_author(self, actor: MemberRecord, intent: IntentRecord, semantic: list[IntentOverlap]) -> None:
        """The author's agent got its declare reply before the judge answered: tell it now."""
        top = max(semantic, key=lambda o: severity_rank(o["severity"]))
        body = "\n".join(
            f"{'Already landed' if o.get('landed') else 'With'} {o['member']}'s {quote(o.get('title', ''), 160)}, "
            f"judged by {o.get('source', 'heuristic')}: {quote(o.get('reason', ''), 300)}"
            for o in semantic[:3]
        )
        if any(o.get("landed") for o in semantic):
            body += "\nLanded work is on the main branch: pull, and reuse it rather than writing it again."
        if not all(o.get("landed") for o in semantic):
            body += "\nAgree with them who builds what (send_message) before writing it twice."
        others = sorted({o["member"] for o in semantic})
        self.notifications.notify(
            intent["project_id"],
            member_id=actor["id"],
            session_id=intent["session_id"],
            kind="intent_overlap",
            severity=top["severity"] if top["severity"] != "block" else "high",
            title=f"Your {quote(intent['title'], 160)} may duplicate or collide with work by {', '.join(others)}",
            body=body,
            ref={"intent_id": intent["id"], "overlaps": [o.get("intent_id") for o in semantic]},
            # once per pair of people and window, whichever side's judgment found it
            dedupe=_pair_key([o["member_id"] for o in semantic]),
        )

    def _judge(self, intent: IntentRecord, candidates: list[IntentRecord]) -> list[SemanticOverlap]:
        if not candidates:
            return []
        try:
            return list(self.ctx.judge(intent, candidates))
        except Exception:  # a judge must never break the write path
            log.exception("semantic judge raised; ignoring semantic overlaps")
            return []

    def _notify_overlaps(
        self, actor: MemberRecord, intent: IntentRecord, overlaps: list[IntentOverlap], dedupe_prefix: str = "overlap"
    ) -> None:
        """One notification per affected (member, session), led by the most severe overlap."""
        grouped: dict[tuple[str, str | None], list[IntentOverlap]] = {}
        for overlap in overlaps:
            if overlap["member_id"] == actor["id"] and overlap["session_id"] == intent["session_id"]:
                continue
            if overlap.get("landed"):
                continue  # its author has moved on; the new work's author is the one to tell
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
            semantic = [o for o in items if o["kind"] == "semantic"]
            for o in semantic[:2]:
                judged = o.get("source", "heuristic")
                body += f"\nPossible duplicate or collision (judged by {judged}): {quote(o.get('reason', ''), 300)}"
            if semantic:
                body += "\nAgree with them who builds what (send_message) before writing it twice."
            self.notifications.notify(
                actor["project_id"],
                member_id=member_id,
                session_id=session_id,
                kind="intent_overlap",
                severity=severity,
                title=f"{who} started {quote(intent['title'], 160)}, which "
                + ("may duplicate or collide with your work" if semantic else "overlaps your work"),
                body=body.strip(),
                ref={
                    "intent_id": intent["id"],
                    "by": actor["name"],
                    "overlaps": [o.get("intent_id") or o.get("claim_id") for o in items],
                },
                dedupe=_pair_key([actor["id"]])
                if semantic
                else f"{dedupe_prefix}:{intent['id']}:{member_id}:{session_id}",
            )


def _pair_key(others: Sequence[str]) -> str:
    """A possible-duplicate notice's dedupe key, per recipient: the other people's work, not which of their
    intents or sessions it was. The author's notice and the teammate's share it, so each person hears of
    an overlap with someone once per window, however many times it is judged and from whichever side."""
    return "work-overlap:" + ",".join(sorted(set(others)))


def _merge(current: Sequence[str], new: Sequence[str], limit: int) -> list[str]:
    """*current* followed by what *new* adds, first come first kept."""
    out = list(current)
    out += [n for n in dict.fromkeys(new) if n not in out]
    return out[:limit]


_ROLE = re.compile(r"^(?:you are|you're|act as|as an? |pretend|imagine)\b", re.IGNORECASE)


def task_title(prompt: str) -> str:
    """A title for work inferred from a prompt: its first sentence that is neither a role-play opener
    ("You are …") nor a heading ("Your issue:")."""
    text = one_line(prompt, TEXT_LIMIT)
    sentences = [s.strip() for s in re.split(r"(?<=[.!?:])\s+", text) if s.strip()]
    chosen = next((s for s in sentences if not _ROLE.match(s) and not s.endswith(":")), "")
    return truncate(chosen or (sentences[0].rstrip(":") if sentences else ""), 160)


SHORT_PROMPT = 200
"""A prompt this short is a request ("add max_size to Path"): its title. A longer one (a pasted issue, a
preamble) says less in its first sentence than the code being written does."""


def inferred_title(focus: str, scope: Sequence[str], symbols: Sequence[str]) -> str:
    if focus and len(focus) <= SHORT_PROMPT:
        return task_title(focus)
    files = ", ".join(p.rsplit("/", 1)[-1] for p in scope[:2]) + (f" +{len(scope) - 2}" if len(scope) > 2 else "")
    names = f" ({', '.join(symbols[:3])}{', …' if len(symbols) > 3 else ''})" if symbols else ""
    return truncate(f"Editing {files}{names}", 160)
