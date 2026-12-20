"""What happens to people's data: how long it stays, how to get a copy, and how to remove it.

* **Retention.** A project keeps activity for ``retention_days`` (default 90) and deletes the rest:
  edits, notifications, events, warnings and ratings, finished intents and claims, ended sessions. It
  runs at most once an hour per project, when someone reads the team status. Decisions stay: they are
  the team's rules, not activity.
* **Export.** Any member can download everything stored about them; an admin can download the project
  (without token or join-code hashes).
* **Forget.** A member (or an admin, for them) removes their activity and their messages to others.
  Their token stops working and their name is replaced by ``forgotten-…`` everywhere it remains
  (decisions they recorded, other people's events), so the name is free again.
"""

from __future__ import annotations

import secrets
from typing import Any, Final

from ..errors import InvalidInput, NotFound, PermissionDenied
from ..records import MemberRecord
from ..tokens import hash_secret, new_token
from .context import ServiceContext

PRUNE_EVERY: Final = 3600.0
DAY: Final = 86400.0


class PrivacyService:
    def __init__(self, ctx: ServiceContext) -> None:
        self.ctx = ctx
        self.store = ctx.store
        self._pruned: dict[str, float] = {}

    # ------------------------------------------------------------------ retention

    def maybe_prune(self, project_id: str) -> dict[str, int]:
        """:meth:`prune`, unless it ran for this project within :data:`PRUNE_EVERY`."""
        now = self.ctx.now()
        if now - self._pruned.get(project_id, float("-inf")) < PRUNE_EVERY:
            return {}
        self._pruned[project_id] = now
        return self.prune(project_id)

    def prune(self, project_id: str) -> dict[str, int]:
        cutoff = self.ctx.now() - self.ctx.settings(project_id).retention_days * DAY
        with self.store.transaction():
            return self.store.lifecycle.prune(project_id, cutoff)

    # ------------------------------------------------------------------ export

    def export(self, actor: MemberRecord, *, everything: bool = False) -> dict[str, Any]:
        project_id = actor["project_id"]
        if everything and actor["role"] != "admin":
            raise PermissionDenied("exporting the whole project needs the admin role")
        data = (
            self.store.lifecycle.project_rows(project_id)
            if everything
            else self.store.lifecycle.member_rows(project_id, actor["id"])
        )
        return {
            "project_id": project_id,
            "member": None if everything else actor["name"],
            "exported_at": self.ctx.now(),
            "retention_days": self.ctx.settings(project_id).retention_days,
            "data": data,
        }

    # ------------------------------------------------------------------ forget

    def forget(self, actor: MemberRecord, name: str | None = None) -> dict[str, Any]:
        """Remove *name*'s data (default: the actor's own). Others need the admin role."""
        project_id = actor["project_id"]
        target = actor
        if name and name.strip().lstrip("@").lower() != actor["name"].lower():
            if actor["role"] != "admin":
                raise PermissionDenied("forgetting another member needs the admin role")
            found = self.store.members.by_name(project_id, name.strip().lstrip("@"))
            if found is None:
                raise NotFound(f"no member named '{name}'")
            target = found
        if target["role"] == "admin" and not any(
            m["role"] == "admin" and m["id"] != target["id"] and not self.store.members.is_revoked(m["id"])
            for m in self.store.members.in_project(project_id)
        ):
            raise InvalidInput("the project's only admin can't be forgotten: make someone else admin first")
        new_name = f"forgotten-{secrets.token_hex(3)}"
        now = self.ctx.now()
        with self.store.transaction():
            removed = self.store.lifecycle.forget(project_id, target["id"], target["name"], new_name)
            self.store.members.revoke(target["id"], hash_secret(new_token()), now)
        self.ctx.emit(project_id, "member.revoked", new_name, {"member": new_name, "forgotten": True})
        return {"member": target["name"], "now_shown_as": new_name, "removed": removed}
