"""Feedback on warnings: was it useful? A team (and Ensemble's authors) can then see how often it is wrong.

Two things are rated, each by a short reference shown next to it:

* ``w<id>``: a warning an agent was shown before an edit (a check that warned or refused), recorded here,
  one per session, file and cause within the project's dedupe window;
* ``n<id>``: a notification that warned (an overlapping intent, an edit that affects you, a merge risk).

Only the person (or their agent) who was warned rates it; rating again replaces the earlier answer.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Final

from ...humanize import truncate
from ..errors import InvalidInput, NotFound
from ..records import (
    ConflictDict,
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


def parse_ref(ref: str) -> tuple[str, int]:
    """``"w12"`` → ``("w", 12)``; anything else is invalid input."""
    text = (ref or "").strip().lower().lstrip("#")
    if len(text) < 2 or text[0] not in "wn" or not text[1:].isdigit():
        raise InvalidInput("a warning reference looks like w12 (before an edit) or n34 (a notification)")
    return text[0], int(text[1:])


class FeedbackService:
    def __init__(self, ctx: ServiceContext, quiet_kinds: Callable[[str], list[str]] | None = None) -> None:
        self.ctx = ctx
        self.store = ctx.store
        self.quiet_kinds = quiet_kinds
        """The kinds auto-quiet stopped in a project (shown in the summary)."""

    # ------------------------------------------------------------------ warnings shown before an edit

    def record_warning(
        self, actor: MemberRecord, session_id: str | None, path: str, conflicts: Sequence[ConflictDict]
    ) -> str:
        """The reference of the warning *actor* is being shown about *path* (the same one while it repeats)."""
        first = conflicts[0]
        about = ",".join(sorted({c["member"] for c in conflicts}))
        kind = str(first["kind"])
        key = f"{actor['id']}|{session_id or ''}|{path}|{kind}|{about}"
        project_id = actor["project_id"]
        now = self.ctx.now()
        window = self.ctx.settings(project_id).dedupe_window
        existing = self.store.warnings.latest(project_id, key, now - window)
        if existing is not None:
            return f"w{existing}"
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
        return f"w{warning_id}"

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
        kinds = sorted(set(sent) | {str(r["kind"]) for r in rows})
        by_kind: list[KindFeedback] = [
            {
                "kind": kind,
                "warnings": sent.get(kind, 0),
                "rated": sum(1 for r in rows if r["kind"] == kind),
                "not_useful": sum(1 for r in not_useful if r["kind"] == kind),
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
        }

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
