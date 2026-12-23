"""Feedback on warnings: was it useful? A team (and Ensemble's authors) can then see how often it is wrong.

Two things are rated, each by a short reference shown next to it:

* ``w<id>``: a warning an agent was shown before an edit (a check that warned or refused), recorded here,
  one per session, file and cause within the project's dedupe window;
* ``n<id>``: a notification that warned (an overlapping intent, an edit that affects you, a merge risk).

Only the person (or their agent) who was warned rates it; rating again replaces the earlier answer.

Agents rarely rate (none did in the dogfood trial), so the summary also says what happened after each
warning, from data the server has anyway: whether the agent *acted* on it (messaged the teammate, asked
for a handoff, changed or dropped its intent) and whether the file later *collided* (a predicted merge
conflict between the same people). See :func:`outcome`.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final

from ...domain import BROADCAST_RECIPIENT
from ...humanize import truncate
from ..errors import InvalidInput, NotFound
from ..records import (
    ConflictDict,
    EventRecord,
    FeedbackReason,
    FeedbackRecord,
    FeedbackSummary,
    KindFeedback,
    MemberRecord,
    RatedWarning,
)
from .context import ServiceContext, clean_text

WARNING_NOTIFICATIONS: Final = ("edit_impact", "intent_overlap", "claim_overlap", "merge_risk")
"""Notification kinds that warn about someone else's work (and so can be rated)."""
REASON_LIMIT: Final = 1000
SUMMARY_DAYS: Final = 30
RECENT_REASONS: Final = 5
DAY: Final = 86400.0
ACT_WINDOW: Final = 30 * 60.0
"""How soon after a warning a reaction counts as acting on it."""
COLLIDE_WINDOW: Final = DAY
"""How long after a warning a predicted merge conflict on its file counts as the warning coming true."""
REACTIONS: Final = ("message", "handoff.requested", "intent.updated", "intent.abandoned")


def parse_ref(ref: str) -> tuple[str, int]:
    """``"w12"`` → ``("w", 12)``; anything else is invalid input."""
    text = (ref or "").strip().lower().lstrip("#")
    if len(text) < 2 or text[0] not in "wn" or not text[1:].isdigit():
        raise InvalidInput("a warning reference looks like w12 (before an edit) or n34 (a notification)")
    return text[0], int(text[1:])


@dataclass
class Shown:
    """One warning an agent was given: when, to whom, about whom (empty: unknown) and which file."""

    kind: str
    member: str
    at: float
    about: frozenset[str]
    path: str


def outcome(shown: Shown, events: Sequence[EventRecord]) -> tuple[bool, bool]:
    """(acted, collided) for one warning, from what happened afterwards.

    *Acted*: within :data:`ACT_WINDOW` the warned member's agent messaged someone it was warned about (or
    everyone), asked for a handoff, or changed or dropped its intent. *Collided*: within
    :data:`COLLIDE_WINDOW` a merge conflict was predicted on the warned file between the warned member and
    someone it was warned about. Neither is proof; together they say whether warnings lead anywhere.
    """
    acted = collided = False
    for e in events:
        dt = e["created_at"] - shown.at
        if dt < 0 or dt > COLLIDE_WINDOW:
            continue
        payload = e["payload"] or {}
        if e["type"] == "merge.predicted":
            members = set(payload.get("members") or [])
            others = members - {shown.member}
            if (
                shown.member in members
                and payload.get("path") == shown.path
                and (not shown.about or others & shown.about)
            ):
                collided = True
        elif e["actor"] == shown.member and dt <= ACT_WINDOW:
            if e["type"] == "message":
                to = str(payload.get("to") or "")
                acted = acted or not shown.about or to in shown.about or to == BROADCAST_RECIPIENT
            else:
                acted = True
    return acted, collided


LOW_ONCE_PER: Final = 24 * 3600.0
"""A low warning ("edited other parts of the file") is shown to a session once, not every dedupe window."""
_TIMES = re.compile(r"just now|\b\d+[mhd] ago|\(expires [^)]*\)")


def _timeless(message: str) -> str:
    """*message* without the times in it ("4m ago", "expires in 1h"), which change while nothing else does."""
    return _TIMES.sub("", message)


class FeedbackService:
    def __init__(self, ctx: ServiceContext, quiet_kinds: Callable[[str], list[str]] | None = None) -> None:
        self.ctx = ctx
        self.store = ctx.store
        self.quiet_kinds = quiet_kinds
        """The kinds auto-quiet stopped in a project (shown in the summary)."""

    # ------------------------------------------------------------------ warnings shown before an edit

    def record_warning(
        self, actor: MemberRecord, session_id: str | None, path: str, conflicts: Sequence[ConflictDict]
    ) -> tuple[str, bool]:
        """The reference of the warning *actor* is being shown about *path*, and whether it is new: the
        same session was not warned about the same file with the same conflicts (kind, teammate,
        severity, what they did) within the dedupe window (low ones: in the session). A repeat keeps its
        reference."""
        first = conflicts[0]
        about = ",".join(sorted({c["member"] for c in conflicts}))
        kind = str(first["kind"])
        # what they did matters once it is serious; "edited other parts of the file" is told once
        low = all(c["severity"] in ("info", "low") for c in conflicts)
        same = sorted(
            {f"{c['kind']}:{c['member']}:{c['severity']}:{'' if low else _timeless(c['message'])}" for c in conflicts}
        )
        key = f"{actor['id']}|{session_id or ''}|{path}|{kind}|{about}|{';'.join(same)}"
        project_id = actor["project_id"]
        now = self.ctx.now()
        # a serious warning is repeated once per dedupe window while it lasts; a low one once per session
        window = LOW_ONCE_PER if low and session_id else self.ctx.settings(project_id).dedupe_window
        existing = self.store.warnings.latest(project_id, key, now - window)
        if existing is not None:
            return f"w{existing}", False
        warning_id = self.store.warnings.insert(
            {
                "project_id": project_id,
                "member_id": actor["id"],
                "session_id": session_id,
                "path": path,
                "kind": kind,
                "about": about,
                "severity": first["severity"],
                "dedupe_key": key,
                "created_at": now,
            }
        )
        return f"w{warning_id}", True

    # ------------------------------------------------------------------ ratings

    def rate(self, actor: MemberRecord, ref: str, useful: bool, reason: str = "") -> FeedbackRecord:
        project_id = actor["project_id"]
        letter, number = parse_ref(ref)
        if letter == "w":
            warning = self.store.warnings.get(project_id, number)
            if warning is None or warning["member_id"] != actor["id"]:
                raise NotFound(f"no warning w{number} was shown to you")
            kind = str(warning["kind"])
        else:
            note = self.store.notifications.get(number)
            if note is None or note["project_id"] != project_id or note["member_id"] != actor["id"]:
                raise NotFound(f"no notification n{number} was sent to you")
            if note["kind"] not in WARNING_NOTIFICATIONS:
                raise InvalidInput(f"n{number} is a {note['kind'].replace('_', ' ')}, not a warning")
            kind = str(note["kind"])
        now = self.ctx.now()
        text = truncate(clean_text(reason), REASON_LIMIT, marker="…")
        normalized = f"{letter}{number}"
        self.store.feedback.upsert(
            {
                "project_id": project_id,
                "member_id": actor["id"],
                "ref": normalized,
                "kind": kind,
                "useful": 1 if useful else 0,
                "reason": text,
                "created_at": now,
            }
        )
        self.ctx.emit(project_id, "warning.rated", actor["name"], {"ref": normalized, "kind": kind, "useful": useful})
        return {"ref": normalized, "kind": kind, "useful": useful, "reason": text, "created_at": now}

    # ------------------------------------------------------------------ what the team sees

    def summary(self, project_id: str, days: float = SUMMARY_DAYS) -> FeedbackSummary:
        since = self.ctx.now() - days * DAY
        sent = self.store.warnings.counts_since(project_id, since)
        for kind, count in self.store.notifications.counts_since(project_id, WARNING_NOTIFICATIONS, since).items():
            sent[kind] = sent.get(kind, 0) + count
        rows = self.store.feedback.since(project_id, since)
        not_useful = [r for r in rows if not r["useful"]]
        shown = self._shown(project_id, since)
        events = self.store.events.of_types(project_id, (*REACTIONS, "merge.predicted"), since)
        outcomes = [(s.kind, *outcome(s, events)) for s in shown]
        kinds = sorted(set(sent) | {str(r["kind"]) for r in rows})
        by_kind: list[KindFeedback] = [
            {
                "kind": kind,
                "warnings": sent.get(kind, 0),
                "rated": sum(1 for r in rows if r["kind"] == kind),
                "not_useful": sum(1 for r in not_useful if r["kind"] == kind),
                "acted": sum(1 for k, acted, _ in outcomes if k == kind and acted),
                "collided": sum(1 for k, _, collided in outcomes if k == kind and collided),
            }
            for kind in kinds
        ]
        reasons: list[FeedbackReason] = [
            {
                "ref": str(r["ref"]),
                "kind": str(r["kind"]),
                "member": str(r["member_name"]),
                "reason": str(r["reason"]),
                "at": float(r["created_at"]),
            }
            for r in not_useful
            if r["reason"]
        ]
        return {
            "days": days,
            "warnings": sum(sent.values()),
            "rated": len(rows),
            "not_useful": len(not_useful),
            "by_kind": by_kind,
            "reasons": reasons[:RECENT_REASONS],
            "quiet": self.quiet_kinds(project_id) if self.quiet_kinds is not None else [],
            "shown": len(shown),
            "acted": sum(1 for _, acted, _ in outcomes if acted),
            "collided": sum(1 for _, _, collided in outcomes if collided),
        }

    def _shown(self, project_id: str, since: float) -> list[Shown]:
        out = [
            Shown(
                str(w["kind"]),
                str(w["member_name"]),
                float(w["created_at"]),
                frozenset(a for a in str(w["about"] or "").split(",") if a),
                str(w["path"]),
            )
            for w in self.store.warnings.since(project_id, since)
        ]
        for n in self.store.notifications.shown_since(project_id, WARNING_NOTIFICATIONS, since):
            ref = n["ref"] or {}
            by = str(ref.get("by") or "")
            out.append(
                Shown(
                    str(n["kind"]),
                    str(n["member_name"]),
                    float(n["delivered_at"]),
                    frozenset({by} if by else ()),
                    str(ref.get("path") or ""),
                )
            )
        return out

    def recent(self, actor: MemberRecord, days: float = 7, limit: int = 20) -> list[RatedWarning]:
        """The warnings *actor* received lately, newest first, with how they rated each."""
        project_id = actor["project_id"]
        since = self.ctx.now() - days * DAY
        items: list[RatedWarning] = []
        for w in self.store.warnings.for_member(project_id, actor["id"], since, limit):
            items.append(
                {
                    "ref": f"w{w['id']}",
                    "kind": w["kind"],
                    "severity": w["severity"],
                    "title": f"Before editing {w['path']}: {w['kind']} ({w['about'] or 'someone'})",
                    "at": w["created_at"],
                    "useful": None,
                }
            )
        for n in self.store.notifications.for_member(project_id, actor["id"], WARNING_NOTIFICATIONS, since, limit):
            items.append(
                {
                    "ref": f"n{n['id']}",
                    "kind": n["kind"],
                    "severity": n["severity"],
                    "title": n["title"],
                    "at": n["created_at"],
                    "useful": None,
                }
            )
        items.sort(key=lambda i: i["at"], reverse=True)
        items = items[:limit]
        rated = self.store.feedback.refs_of(project_id, actor["id"], [i["ref"] for i in items])
        for item in items:
            item["useful"] = rated.get(item["ref"])
        return items
