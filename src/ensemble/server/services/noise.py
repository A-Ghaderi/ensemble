"""Fewer warnings people don't want: mutes a member sets, and kinds the team keeps rating not useful.

Two mechanisms, both applied where warnings are made (a check before an edit, a notification):

* **Mutes.** A member says "not about this, for a while": a path or glob, a teammate, a kind of
  warning, or a combination, for up to 30 days. They are personal: nobody else's warnings change.
* **Auto-quiet.** When the team rated a kind of warning at least :data:`QUIET_MIN_RATINGS` times in
  the last :data:`QUIET_DAYS` days and :data:`QUIET_SHARE` or more of those ratings said "not useful",
  low and medium warnings of that kind stop for everyone. They come back when ratings recover, or
  when an admin sets ``auto_quiet`` off.

Neither ever hides a refused edit: a ``block`` conflict always reaches the agent, and auto-quiet
never touches ``high`` warnings.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Final

from ...domain import Severity, severity_rank
from ...paths import matches, normalize_pattern
from ..conflicts import Conflict
from ..errors import InvalidInput, NotFound
from ..records import MemberRecord, MuteRecord
from ..storage.database import Row
from .context import ServiceContext

KINDS: Final = ("edit", "intent", "claim", "dependency", "semantic", "merge")
"""Kinds of warning a mute can name (a conflict's kind; notifications map onto them)."""
NOTIFICATION_KINDS: Final[Mapping[str, str]] = {
    "edit_impact": "edit",
    "intent_overlap": "intent",
    "claim_overlap": "claim",
    "merge_risk": "merge",
}
MAX_MINUTES: Final = 30 * 24 * 60
MAX_MUTES: Final = 50
QUIET_DAYS: Final = 14
QUIET_MIN_RATINGS: Final = 5
QUIET_SHARE: Final = 0.6
QUIETABLE: Final = severity_rank("medium")
"""Auto-quiet removes warnings up to this severity."""


def kind_of(kind: str) -> str:
    """The mute kind of a conflict kind or a warning notification kind."""
    return NOTIFICATION_KINDS.get(kind, kind)


def _matches(mute: Row | MuteRecord, kind: str, about: str, path: str) -> bool:
    if mute["kind"] and mute["kind"] != kind:
        return False
    if mute["about"] and mute["about"] != about:
        return False
    return not mute["path"] or bool(path and matches(str(mute["path"]), path))


class NoiseService:
    def __init__(self, ctx: ServiceContext) -> None:
        self.ctx = ctx
        self.store = ctx.store

    # ------------------------------------------------------------------ mutes

    def mute(
        self, actor: MemberRecord, *, path: str = "", member: str = "", kind: str = "", minutes: float = 240
    ) -> MuteRecord:
        project_id = actor["project_id"]
        pattern = normalize_pattern(path) if path.strip() else ""
        about = member.strip().lstrip("@")
        kind = kind.strip().lower()
        if not (pattern or about or kind):
            raise InvalidInput("say what to mute: a path or glob, a teammate, or a kind of warning")
        if kind and kind not in KINDS:
            raise InvalidInput(f"kind must be one of {', '.join(KINDS)}")
        if about:
            found = self.store.members.by_name(project_id, about)
            if found is None:
                raise NotFound(f"no member named {about} in this project")
            about = found["name"]
        if not 1 <= minutes <= MAX_MINUTES:
            raise InvalidInput("a mute lasts from 1 minute to 30 days")
        now = self.ctx.now()
        if len(self.store.mutes.active(project_id, actor["id"], now)) >= MAX_MUTES:
            raise InvalidInput(f"you already have {MAX_MUTES} mutes: remove some with `ensemble unmute`")
        ends_at = now + minutes * 60
        mute_id = self.store.mutes.insert(
            {
                "project_id": project_id,
                "member_id": actor["id"],
                "path": pattern,
                "about": about,
                "kind": kind,
                "ends_at": ends_at,
                "created_at": now,
            }
        )
        return {"id": mute_id, "path": pattern, "about": about, "kind": kind, "ends_at": ends_at}

    def mutes(self, actor: MemberRecord) -> list[MuteRecord]:
        return [
            {"id": int(m["id"]), "path": m["path"], "about": m["about"], "kind": m["kind"], "ends_at": m["ends_at"]}
            for m in self.store.mutes.active(actor["project_id"], actor["id"], self.ctx.now())
        ]

    def unmute(self, actor: MemberRecord, mute_id: int | None = None) -> int:
        removed = self.store.mutes.delete(actor["project_id"], actor["id"], mute_id)
        if mute_id is not None and not removed:
            raise NotFound(f"you have no mute {mute_id}")
        return removed

    # ------------------------------------------------------------------ auto-quiet

    def quiet_kinds(self, project_id: str) -> list[str]:
        """Kinds the team has rated not useful often enough to stop their low and medium warnings."""
        if not self.ctx.settings(project_id).auto_quiet:
            return []
        rated: dict[str, list[bool]] = {}
        for row in self.store.feedback.since(project_id, self.ctx.now() - QUIET_DAYS * 86400):
            rated.setdefault(kind_of(str(row["kind"])), []).append(bool(row["useful"]))
        return sorted(
            kind
            for kind, votes in rated.items()
            if len(votes) >= QUIET_MIN_RATINGS and votes.count(False) / len(votes) >= QUIET_SHARE
        )

    # ------------------------------------------------------------------ applying them

    def _hidden(
        self, mutes: Iterable[Row], quiet: Iterable[str], kind: str, severity: Severity | str, about: str, path: str
    ) -> bool:
        rank = severity_rank(severity)
        if rank >= severity_rank("block"):
            return False
        if rank <= QUIETABLE and kind in quiet:
            return True
        return any(_matches(m, kind, about, path) for m in mutes)

    def filter_conflicts(self, actor: MemberRecord, path: str, conflicts: list[Conflict]) -> list[Conflict]:
        """*conflicts* without those *actor* muted or the team quieted."""
        if not conflicts:
            return conflicts
        project_id = actor["project_id"]
        mutes = self.store.mutes.active(project_id, actor["id"], self.ctx.now())
        quiet = self.quiet_kinds(project_id)
        if not mutes and not quiet:
            return conflicts
        return [c for c in conflicts if not self._hidden(mutes, quiet, c.kind, c.severity, c.member, c.path or path)]

    def wanted(self, project_id: str, member_id: str, kind: str, severity: Severity, ref: Mapping[str, object]) -> bool:
        """Whether a notification should reach *member_id* (only warning kinds can be muted)."""
        if kind not in NOTIFICATION_KINDS:
            return True
        mutes = self.store.mutes.active(project_id, member_id, self.ctx.now())
        quiet = self.quiet_kinds(project_id)
        if not mutes and not quiet:
            return True
        about, path = str(ref.get("by") or ""), str(ref.get("path") or "")
        return not self._hidden(mutes, quiet, kind_of(kind), severity, about, path)
