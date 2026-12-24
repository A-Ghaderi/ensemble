"""Typed data access: every SQL statement in Ensemble lives in this module.

One repository per table, grouped under :class:`Store`. Repositories know nothing about business
rules (who may do what, what counts as a conflict); they translate between rows and records.
Columns are always listed explicitly so the API never leaks a column by accident.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any, cast

from ...domain import ClaimMode, ClaimSource, EventType, IntentStatus, NotificationKind, Role, Severity
from ..records import (
    ClaimRecord,
    DecisionRecord,
    EditRecord,
    EventRecord,
    HotFile,
    IntentRecord,
    JSONObject,
    MemberRecord,
    NotificationRecord,
    ProjectRecord,
    PullRecord,
    SessionRecord,
    WorkspaceRecord,
)
from ..settings import ProjectSettings
from .database import Database, Row, placeholders

_MEMBER_COLUMNS = "id, project_id, name, role, created_at"
_SESSION_SELECT = (
    "SELECT s.id, s.project_id, s.member_id, m.name AS member_name, s.external_id, s.agent, s.cwd, s.branch, "
    "s.head, s.focus, s.status, s.started_at, s.last_seen, s.ended_at "
    "FROM sessions s JOIN members m ON m.id = s.member_id"
)
_INTENT_SELECT = (
    "SELECT i.id, i.project_id, i.member_id, m.name AS member_name, i.session_id, i.title, i.description, "
    "i.scope, i.symbols, i.status, i.handoff_note, i.created_at, i.updated_at, i.implicit, i.signatures "
    "FROM intents i JOIN members m ON m.id = i.member_id"
)
_CLAIM_SELECT = (
    "SELECT c.id, c.project_id, c.member_id, m.name AS member_name, c.session_id, c.intent_id, c.pattern, "
    "c.symbol, c.mode, c.source, c.reason, c.created_at, c.expires_at, c.released_at "
    "FROM claims c JOIN members m ON m.id = c.member_id"
)
_EDIT_SELECT = (
    "SELECT e.id, e.project_id, e.member_id, m.name AS member_name, e.session_id, e.path, e.symbols, e.tool, "
    "e.lines_added, e.lines_removed, e.created_at "
    "FROM edits e JOIN members m ON m.id = e.member_id"
)
_NOTIFICATION_COLUMNS = (
    "id, project_id, member_id, session_id, kind, severity, title, body, ref, dedupe_key, created_at, "
    "delivered_at, acked_at"
)
_DECISION_SELECT = (
    "SELECT d.id, d.project_id, d.member_id, m.name AS member_name, d.title, d.body, d.tags, d.status, d.created_at "
    "FROM decisions d JOIN members m ON m.id = d.member_id"
)
_EVENT_COLUMNS = "id, project_id, type, actor, payload, created_at"
_WORKSPACE_SELECT = (
    "SELECT w.id, w.project_id, w.member_id, m.name AS member_name, w.key, w.host, w.root, w.branch, w.base_ref, "
    "w.base_commit, w.head, w.files, w.updated_at FROM workspaces w JOIN members m ON m.id = w.member_id"
)


class _Repo:
    def __init__(self, db: Database) -> None:
        self.db = db


# --------------------------------------------------------------------------- projects & members


class Projects(_Repo):
    def insert(self, *, id: str, name: str, join_code_hash: str, settings: ProjectSettings, created_at: float) -> None:
        self.db.insert(
            "projects",
            {
                "id": id,
                "name": name,
                "join_code_hash": join_code_hash,
                "settings": dict(settings.to_dict()),
                "created_at": created_at,
            },
        )

    def settings_by_id(self) -> dict[str, JSONObject]:
        """Every project's stored settings (for routing events from outside, e.g. GitHub webhooks)."""
        return {row["id"]: row["settings"] for row in self.db.all("SELECT id, settings FROM projects")}

    def get(self, project_id: str) -> ProjectRecord | None:
        row = self.db.one("SELECT id, name, settings, created_at FROM projects WHERE id = ?", (project_id,))
        if row is None:
            return None
        row["settings"] = ProjectSettings.from_stored(row["settings"]).to_dict()
        return cast(ProjectRecord, row)

    def join_code_hash(self, project_id: str) -> str | None:
        value = self.db.scalar("SELECT join_code_hash FROM projects WHERE id = ?", (project_id,))
        return str(value) if value is not None else None

    def set_join_code_hash(self, project_id: str, code_hash: str) -> None:
        self.db.update("projects", "id", project_id, {"join_code_hash": code_hash})

    def set_settings(self, project_id: str, settings: ProjectSettings) -> None:
        self.db.update("projects", "id", project_id, {"settings": dict(settings.to_dict())})


class Members(_Repo):
    def insert(self, *, id: str, project_id: str, name: str, token_hash: str, role: Role, created_at: float) -> None:
        self.db.insert(
            "members",
            {
                "id": id,
                "project_id": project_id,
                "name": name,
                "token_hash": token_hash,
                "role": role,
                "created_at": created_at,
            },
        )

    def get(self, member_id: str) -> MemberRecord | None:
        return cast(
            "MemberRecord | None", self.db.one(f"SELECT {_MEMBER_COLUMNS} FROM members WHERE id = ?", (member_id,))
        )

    def by_token_hash(self, token_hash: str) -> MemberRecord | None:
        return cast(
            "MemberRecord | None",
            self.db.one(
                f"SELECT {_MEMBER_COLUMNS} FROM members WHERE token_hash = ? AND revoked_at IS NULL", (token_hash,)
            ),
        )

    def by_name(self, project_id: str, name: str) -> MemberRecord | None:
        """Case-insensitive lookup."""
        return cast(
            "MemberRecord | None",
            self.db.one(
                f"SELECT {_MEMBER_COLUMNS} FROM members WHERE project_id = ? AND name = ? COLLATE NOCASE",
                (project_id, name),
            ),
        )

    def in_project(self, project_id: str) -> list[MemberRecord]:
        """Current members (revoked ones are left out)."""
        rows = self.db.all(
            f"SELECT {_MEMBER_COLUMNS} FROM members WHERE project_id = ? AND revoked_at IS NULL ORDER BY name",
            (project_id,),
        )
        return cast(list[MemberRecord], rows)

    def is_revoked(self, member_id: str) -> bool:
        row = self.db.one("SELECT revoked_at FROM members WHERE id = ?", (member_id,))
        return row is not None and row["revoked_at"] is not None

    def set_token_hash(self, member_id: str, token_hash: str) -> None:
        self.db.update("members", "id", member_id, {"token_hash": token_hash})

    def revoke(self, member_id: str, dead_token_hash: str, at: float) -> None:
        """Mark revoked and overwrite the token hash, so the old token can never match again."""
        self.db.update("members", "id", member_id, {"token_hash": dead_token_hash, "revoked_at": at})


# --------------------------------------------------------------------------- sessions


class Sessions(_Repo):
    def insert(self, values: Mapping[str, Any]) -> None:
        self.db.insert("sessions", values)

    def get(self, project_id: str, session_id: str) -> SessionRecord | None:
        row = self.db.one(f"{_SESSION_SELECT} WHERE s.id = ? AND s.project_id = ?", (session_id, project_id))
        return cast("SessionRecord | None", row)

    def by_external_id(self, project_id: str, member_id: str, external_id: str) -> SessionRecord | None:
        row = self.db.one(
            f"{_SESSION_SELECT} WHERE s.project_id = ? AND s.member_id = ? AND s.external_id = ?",
            (project_id, member_id, external_id),
        )
        return cast("SessionRecord | None", row)

    def latest_live_for_cwd(
        self, project_id: str, member_id: str, cwd: str, agents: Sequence[str]
    ) -> SessionRecord | None:
        row = self.db.one(
            f"{_SESSION_SELECT} WHERE s.project_id = ? AND s.member_id = ? AND s.cwd = ? "
            f"AND s.agent IN ({placeholders(agents)}) AND s.status != 'ended' ORDER BY s.last_seen DESC LIMIT 1",
            (project_id, member_id, cwd, *agents),
        )
        return cast("SessionRecord | None", row)

    def live(self, project_id: str) -> list[SessionRecord]:
        rows = self.db.all(
            f"{_SESSION_SELECT} WHERE s.project_id = ? AND s.status != 'ended' ORDER BY s.last_seen DESC", (project_id,)
        )
        return cast(list[SessionRecord], rows)

    def is_live(self, session_id: str) -> bool:
        status = self.db.scalar("SELECT status FROM sessions WHERE id = ?", (session_id,))
        return status is not None and status != "ended"

    def update(self, session_id: str, values: Mapping[str, Any]) -> None:
        self.db.update("sessions", "id", session_id, values)

    def end_for_member(self, member_id: str, at: float) -> int:
        return self.db.execute(
            "UPDATE sessions SET status = 'ended', ended_at = ? WHERE member_id = ? AND status != 'ended'",
            (at, member_id),
        )

    def mark_idle(self, project_id: str, silent_since: float) -> int:
        return self.db.execute(
            "UPDATE sessions SET status = 'idle' WHERE project_id = ? AND status = 'active' AND last_seen < ?",
            (project_id, silent_since),
        )

    def silent_since(self, project_id: str, before: float) -> list[SessionRecord]:
        rows = self.db.all(
            f"{_SESSION_SELECT} WHERE s.project_id = ? AND s.status != 'ended' AND s.last_seen < ?",
            (project_id, before),
        )
        return cast(list[SessionRecord], rows)


# --------------------------------------------------------------------------- intents & claims


def _intent(row: Row) -> IntentRecord:
    row["implicit"] = bool(row.get("implicit"))
    return cast(IntentRecord, row)


class Intents(_Repo):
    def insert(self, values: Mapping[str, Any]) -> None:
        self.db.insert("intents", values)

    def get(self, project_id: str, intent_id: str) -> IntentRecord | None:
        row = self.db.one(f"{_INTENT_SELECT} WHERE i.id = ? AND i.project_id = ?", (intent_id, project_id))
        return _intent(row) if row else None

    def with_status(self, project_id: str, statuses: Sequence[IntentStatus]) -> list[IntentRecord]:
        rows = self.db.all(
            f"{_INTENT_SELECT} WHERE i.project_id = ? AND i.status IN ({placeholders(statuses)}) "
            "ORDER BY i.updated_at DESC",
            (project_id, *statuses),
        )
        return [_intent(r) for r in rows]

    def recent(self, project_id: str, limit: int) -> list[IntentRecord]:
        rows = self.db.all(
            f"{_INTENT_SELECT} WHERE i.project_id = ? ORDER BY i.updated_at DESC LIMIT ?", (project_id, limit)
        )
        return [_intent(r) for r in rows]

    def update(self, intent_id: str, values: Mapping[str, Any]) -> None:
        self.db.update("intents", "id", intent_id, values)

    def delete_implicit(self, session_id: str) -> int:
        """Drop a session's inferred intents (they never hold claims)."""
        return self.db.execute("DELETE FROM intents WHERE session_id = ? AND implicit = 1", (session_id,))

    def pause_active_for_member(self, member_id: str, at: float) -> int:
        return self.db.execute(
            "UPDATE intents SET status = 'paused', updated_at = ? WHERE member_id = ? AND status = 'active'",
            (at, member_id),
        )

    def pause_active_for_session(self, session_id: str, at: float) -> int:
        return self.db.execute(
            "UPDATE intents SET status = 'paused', updated_at = ? WHERE session_id = ? AND status = 'active'",
            (at, session_id),
        )


class Claims(_Repo):
    def insert(
        self,
        *,
        id: str,
        project_id: str,
        member_id: str,
        session_id: str | None,
        intent_id: str | None,
        pattern: str,
        symbol: str | None,
        mode: ClaimMode,
        source: ClaimSource,
        reason: str | None,
        created_at: float,
        expires_at: float,
    ) -> None:
        self.db.insert(
            "claims",
            {
                "id": id,
                "project_id": project_id,
                "member_id": member_id,
                "session_id": session_id,
                "intent_id": intent_id,
                "pattern": pattern,
                "symbol": symbol,
                "mode": mode,
                "source": source,
                "reason": reason,
                "created_at": created_at,
                "expires_at": expires_at,
            },
        )

    def get(self, claim_id: str) -> ClaimRecord | None:
        return cast("ClaimRecord | None", self.db.one(f"{_CLAIM_SELECT} WHERE c.id = ?", (claim_id,)))

    def active(self, project_id: str, now: float) -> list[ClaimRecord]:
        rows = self.db.all(
            f"{_CLAIM_SELECT} WHERE c.project_id = ? AND c.released_at IS NULL AND c.expires_at > ? "
            "ORDER BY c.created_at",
            (project_id, now),
        )
        return cast(list[ClaimRecord], rows)

    def live_auto_claim(self, session_id: str, path: str, now: float) -> str | None:
        """Id of the session's unexpired implicit lease on *path*, if any."""
        value = self.db.scalar(
            "SELECT id FROM claims WHERE session_id = ? AND pattern = ? AND source = 'auto' "
            "AND released_at IS NULL AND expires_at > ?",
            (session_id, path, now),
        )
        return str(value) if value is not None else None

    def extend(self, claim_id: str, expires_at: float) -> None:
        """Lengthen a claim to *expires_at* (never shortens it: an older edit may be recorded late)."""
        self.db.execute(  # CASE, not MAX: two-argument MAX is SQLite's, GREATEST is Postgres's
            "UPDATE claims SET expires_at = CASE WHEN expires_at > ? THEN expires_at ELSE ? END WHERE id = ?",
            (expires_at, expires_at, claim_id),
        )

    def release(self, claim_ids: Sequence[str], at: float) -> int:
        if not claim_ids:
            return 0
        return self.db.execute(
            f"UPDATE claims SET released_at = ? WHERE released_at IS NULL AND id IN ({placeholders(claim_ids)})",
            (at, *claim_ids),
        )

    def release_for_member(self, member_id: str, at: float) -> int:
        """Every active claim a member holds, however it was made (used when revoking them)."""
        return self.db.execute(
            "UPDATE claims SET released_at = ? WHERE member_id = ? AND released_at IS NULL", (at, member_id)
        )

    def release_session_leases(self, session_id: str, at: float) -> int:
        """Release a session's own claims; claims made through an intent outlive the session."""
        return self.db.execute(
            "UPDATE claims SET released_at = ? WHERE session_id = ? AND released_at IS NULL AND intent_id IS NULL",
            (at, session_id),
        )

    def release_for_intent(self, intent_id: str, at: float) -> int:
        return self.db.execute(
            "UPDATE claims SET released_at = ? WHERE intent_id = ? AND released_at IS NULL", (at, intent_id)
        )


# --------------------------------------------------------------------------- activity


class Edits(_Repo):
    def insert(self, values: Mapping[str, Any]) -> int:
        return self.db.insert("edits", values)

    def since(self, project_id: str, since: float, path: str | None = None) -> list[EditRecord]:
        if path is None:
            rows = self.db.all(
                f"{_EDIT_SELECT} WHERE e.project_id = ? AND e.created_at > ? ORDER BY e.created_at", (project_id, since)
            )
        else:
            rows = self.db.all(
                f"{_EDIT_SELECT} WHERE e.project_id = ? AND e.path = ? AND e.created_at > ? ORDER BY e.created_at",
                (project_id, path, since),
            )
        return cast(list[EditRecord], rows)

    def latest_for_path(self, project_id: str, path: str, limit: int) -> list[EditRecord]:
        rows = self.db.all(
            f"{_EDIT_SELECT} WHERE e.project_id = ? AND e.path = ? ORDER BY e.created_at DESC LIMIT ?",
            (project_id, path, limit),
        )
        return cast(list[EditRecord], rows)

    def hot_files(self, project_id: str, since: float, limit: int) -> list[HotFile]:
        rows = self.db.all(
            "SELECT e.path, COUNT(*) AS edits, GROUP_CONCAT(DISTINCT m.name) AS members, MAX(e.created_at) AS last_at "
            "FROM edits e JOIN members m ON m.id = e.member_id WHERE e.project_id = ? AND e.created_at > ? "
            "GROUP BY e.path ORDER BY edits DESC, last_at DESC LIMIT ?",
            (project_id, since, limit),
        )
        for row in rows:
            row["members"] = sorted(set(row["members"].split(","))) if row["members"] else []
        return cast(list[HotFile], rows)


class Deps(_Repo):
    def upsert(self, project_id: str, path: str, imports: list[str], at: float) -> None:
        self.db.execute(
            "INSERT INTO deps (project_id, path, imports, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(project_id, path) DO UPDATE SET imports = excluded.imports, updated_at = excluded.updated_at",
            (project_id, path, imports, at),
        )

    def imports_of(self, project_id: str, path: str) -> list[str]:
        row = self.db.one("SELECT imports FROM deps WHERE project_id = ? AND path = ?", (project_id, path))
        return list(row["imports"]) if row else []

    def dependents_of(self, project_id: str, path: str) -> list[str]:
        """Files whose recorded imports include *path*."""
        rows = self.db.all(
            "SELECT d.path FROM deps d WHERE d.project_id = ? AND EXISTS "
            "(SELECT 1 FROM json_each(d.imports) j WHERE j.value = ?) ORDER BY d.path",
            (project_id, path),
        )
        return [str(r["path"]) for r in rows]


# --------------------------------------------------------------------------- notifications, decisions, events


class Notifications(_Repo):
    def insert(
        self,
        *,
        project_id: str,
        member_id: str,
        session_id: str | None,
        kind: NotificationKind,
        severity: Severity,
        title: str,
        body: str,
        ref: JSONObject,
        dedupe_key: str | None,
        created_at: float,
    ) -> int:
        return self.db.insert(
            "notifications",
            {
                "project_id": project_id,
                "member_id": member_id,
                "session_id": session_id,
                "kind": kind,
                "severity": severity,
                "title": title,
                "body": body,
                "ref": ref,
                "dedupe_key": dedupe_key,
                "created_at": created_at,
            },
        )

    def exists_since(self, project_id: str, member_id: str, dedupe_key: str, since: float) -> bool:
        return (
            self.db.scalar(
                "SELECT 1 FROM notifications "
                "WHERE project_id = ? AND member_id = ? AND dedupe_key = ? AND created_at > ?",
                (project_id, member_id, dedupe_key, since),
            )
            is not None
        )

    def unacked(
        self, project_id: str, member_id: str, *, session_id: str | None, include_delivered: bool, limit: int
    ) -> list[NotificationRecord]:
        """Oldest-first unacknowledged notifications for a member (and optionally one of their sessions)."""
        conditions = ["project_id = ?", "member_id = ?", "acked_at IS NULL"]
        params: list[Any] = [project_id, member_id]
        if session_id:
            conditions.append("(session_id IS NULL OR session_id = ?)")
            params.append(session_id)
        if not include_delivered:
            conditions.append("delivered_at IS NULL")
        rows = self.db.all(
            f"SELECT {_NOTIFICATION_COLUMNS} FROM notifications WHERE {' AND '.join(conditions)} "
            "ORDER BY id DESC LIMIT ?",
            (*params, limit),
        )
        rows.reverse()
        return cast(list[NotificationRecord], rows)

    def mark_delivered(self, project_id: str, member_id: str, ids: Sequence[int], at: float) -> int:
        """Mark the member's own notifications delivered (ids of other members are ignored)."""
        if not ids:
            return 0
        return self.db.execute(
            "UPDATE notifications SET delivered_at = ? "
            f"WHERE project_id = ? AND member_id = ? AND delivered_at IS NULL AND id IN ({placeholders(ids)})",
            (at, project_id, member_id, *ids),
        )

    def created_after(self, project_id: str, member_id: str, after_id: int, limit: int) -> list[NotificationRecord]:
        """The member's unacknowledged notifications newer than *after_id*, oldest first."""
        rows = self.db.all(
            f"SELECT {_NOTIFICATION_COLUMNS} FROM notifications "
            "WHERE project_id = ? AND member_id = ? AND id > ? AND acked_at IS NULL ORDER BY id LIMIT ?",
            (project_id, member_id, after_id, limit),
        )
        return cast(list[NotificationRecord], rows)

    def read_since(self, project_id: str, member_id: str, since: float) -> list[int]:
        """Ids of the member's notifications delivered or acknowledged at or after *since*."""
        rows = self.db.all(
            "SELECT id FROM notifications WHERE project_id = ? AND member_id = ? "
            "AND (delivered_at >= ? OR acked_at >= ?) ORDER BY id",
            (project_id, member_id, since, since),
        )
        return [int(r["id"]) for r in rows]

    def last_id(self, project_id: str, member_id: str) -> int:
        return int(
            self.db.scalar(
                "SELECT COALESCE(MAX(id), 0) FROM notifications WHERE project_id = ? AND member_id = ?",
                (project_id, member_id),
            )
        )

    def ack(self, project_id: str, member_id: str, ids: Sequence[int], at: float) -> int:
        if not ids:
            return 0
        return self.db.execute(
            "UPDATE notifications SET acked_at = ?, delivered_at = COALESCE(delivered_at, ?) "
            f"WHERE project_id = ? AND member_id = ? AND id IN ({placeholders(ids)})",
            (at, at, project_id, member_id, *ids),
        )

    def get(self, notification_id: int) -> NotificationRecord | None:
        row = self.db.one(f"SELECT {_NOTIFICATION_COLUMNS} FROM notifications WHERE id = ?", (notification_id,))
        return cast(NotificationRecord, row) if row is not None else None

    def counts_since(self, project_id: str, kinds: Sequence[str], since: float) -> dict[str, int]:
        rows = self.db.all(
            "SELECT kind, COUNT(*) AS n FROM notifications WHERE project_id = ? AND created_at > ? "
            f"AND kind IN ({placeholders(kinds)}) GROUP BY kind",
            (project_id, since, *kinds),
        )
        return {str(r["kind"]): int(r["n"]) for r in rows}

    def for_member(
        self, project_id: str, member_id: str, kinds: Sequence[str], since: float, limit: int
    ) -> list[NotificationRecord]:
        rows = self.db.all(
            f"SELECT {_NOTIFICATION_COLUMNS} FROM notifications WHERE project_id = ? AND member_id = ? "
            f"AND created_at > ? AND kind IN ({placeholders(kinds)}) ORDER BY id DESC LIMIT ?",
            (project_id, member_id, since, *kinds, limit),
        )
        return cast(list[NotificationRecord], rows)

    def shown_since(self, project_id: str, kinds: Sequence[str], since: float) -> list[Row]:
        """Notifications of *kinds* an agent was actually given since *since*, with the recipient's name."""
        return self.db.all(
            "SELECT n.id, n.kind, n.severity, n.ref, n.delivered_at, m.name AS member_name FROM notifications n "
            "JOIN members m ON m.id = n.member_id WHERE n.project_id = ? AND n.delivered_at > ? "
            f"AND n.kind IN ({placeholders(kinds)}) ORDER BY n.id",
            (project_id, since, *kinds),
        )

    def detach_undelivered(self, session_id: str) -> None:
        """Hand a closing session's unread notifications to its member's next session."""
        self.db.execute(
            "UPDATE notifications SET session_id = NULL WHERE session_id = ? AND delivered_at IS NULL", (session_id,)
        )


class Decisions(_Repo):
    def insert(self, values: Mapping[str, Any]) -> None:
        self.db.insert("decisions", values)

    def get(self, project_id: str, decision_id: str) -> DecisionRecord | None:
        row = self.db.one(f"{_DECISION_SELECT} WHERE d.id = ? AND d.project_id = ?", (decision_id, project_id))
        return cast("DecisionRecord | None", row)

    def search(
        self, project_id: str, query: str | None, *, include_superseded: bool, limit: int
    ) -> list[DecisionRecord]:
        conditions = ["d.project_id = ?"]
        params: list[Any] = [project_id]
        if not include_superseded:
            conditions.append("d.status = 'active'")
        if query:
            conditions.append("(d.title LIKE ? OR d.body LIKE ? OR d.tags LIKE ?)")
            like = f"%{query}%"
            params += [like, like, like]
        rows = self.db.all(
            f"{_DECISION_SELECT} WHERE {' AND '.join(conditions)} ORDER BY d.created_at DESC LIMIT ?", (*params, limit)
        )
        return cast(list[DecisionRecord], rows)

    def set_status(self, decision_id: str, status: str) -> None:
        self.db.update("decisions", "id", decision_id, {"status": status})


class Events(_Repo):
    def append(self, project_id: str, type: EventType, actor: str | None, payload: JSONObject, at: float) -> int:
        return self.db.insert(
            "events", {"project_id": project_id, "type": type, "actor": actor, "payload": payload, "created_at": at}
        )

    def latest(self, project_id: str, limit: int) -> list[EventRecord]:
        rows = self.db.all(
            f"SELECT {_EVENT_COLUMNS} FROM events WHERE project_id = ? ORDER BY id DESC LIMIT ?", (project_id, limit)
        )
        rows.reverse()
        return cast(list[EventRecord], rows)

    def after(self, project_id: str, after_id: int, limit: int) -> list[EventRecord]:
        rows = self.db.all(
            f"SELECT {_EVENT_COLUMNS} FROM events WHERE project_id = ? AND id > ? ORDER BY id LIMIT ?",
            (project_id, after_id, limit),
        )
        return cast(list[EventRecord], rows)

    def last_id(self, project_id: str) -> int:
        return int(self.db.scalar("SELECT COALESCE(MAX(id), 0) FROM events WHERE project_id = ?", (project_id,)))

    def of_types(self, project_id: str, types: Sequence[str], since: float) -> list[EventRecord]:
        rows = self.db.all(
            f"SELECT {_EVENT_COLUMNS} FROM events WHERE project_id = ? AND created_at > ? "
            f"AND type IN ({placeholders(types)}) ORDER BY id",
            (project_id, since, *types),
        )
        return cast(list[EventRecord], rows)


class Workspaces(_Repo):
    def upsert(self, project_id: str, member_id: str, key: str, values: Mapping[str, Any], new_id: str) -> str:
        """Insert or replace the member's workspace *key*; returns its id."""
        existing = self.db.scalar(
            "SELECT id FROM workspaces WHERE project_id = ? AND member_id = ? AND key = ?", (project_id, member_id, key)
        )
        if existing is not None:
            self.db.update("workspaces", "id", existing, values)
            return str(existing)
        self.db.insert(
            "workspaces", {"id": new_id, "project_id": project_id, "member_id": member_id, "key": key, **values}
        )
        return new_id

    def get(self, workspace_id: str) -> WorkspaceRecord | None:
        return cast("WorkspaceRecord | None", self.db.one(f"{_WORKSPACE_SELECT} WHERE w.id = ?", (workspace_id,)))

    def updated_since(self, project_id: str, since: float) -> list[WorkspaceRecord]:
        rows = self.db.all(
            f"{_WORKSPACE_SELECT} WHERE w.project_id = ? AND w.updated_at > ? ORDER BY w.updated_at DESC",
            (project_id, since),
        )
        return cast(list[WorkspaceRecord], rows)

    def delete(self, project_id: str, member_id: str, key: str) -> int:
        return self.db.execute(
            "DELETE FROM workspaces WHERE project_id = ? AND member_id = ? AND key = ?", (project_id, member_id, key)
        )


class GitHubPulls(_Repo):
    _SELECT = (
        "SELECT project_id, repo, number, installation_id, title, author, head_ref, head_sha, base_ref, state, "
        "check_run_id, check_sha, comment_id, conclusion, findings, evaluated_event, updated_at, body, changes, "
        "signatures FROM github_pulls"
    )

    def get(self, project_id: str, repo: str, number: int) -> PullRecord | None:
        row = self.db.one(
            f"{self._SELECT} WHERE project_id = ? AND repo = ? AND number = ?", (project_id, repo, number)
        )
        return cast("PullRecord | None", row)

    def upsert(self, project_id: str, repo: str, number: int, values: Mapping[str, Any]) -> None:
        if self.get(project_id, repo, number) is None:
            self.db.insert("github_pulls", {"project_id": project_id, "repo": repo, "number": number, **values})
            return
        assignments = ", ".join(f"{column} = ?" for column in values)
        self.db.execute(
            f"UPDATE github_pulls SET {assignments} WHERE project_id = ? AND repo = ? AND number = ?",
            [*values.values(), project_id, repo, number],
        )

    def open_in(self, project_id: str) -> list[PullRecord]:
        rows = self.db.all(f"{self._SELECT} WHERE project_id = ? AND state = 'open' ORDER BY number", (project_id,))
        return cast(list[PullRecord], rows)

    def projects_with_open(self) -> list[str]:
        return [
            r["project_id"] for r in self.db.all("SELECT DISTINCT project_id FROM github_pulls WHERE state = 'open'")
        ]


class GitHubIdentities(_Repo):
    def member_id(self, project_id: str, github_id: int) -> str | None:
        row = self.db.one(
            "SELECT member_id FROM github_identities WHERE project_id = ? AND github_id = ?", (project_id, github_id)
        )
        return str(row["member_id"]) if row else None

    def member_by_login(self, project_id: str, login: str) -> str | None:
        row = self.db.one(
            "SELECT member_id FROM github_identities WHERE project_id = ? AND lower(login) = lower(?)",
            (project_id, login),
        )
        return str(row["member_id"]) if row else None

    def link(self, project_id: str, github_id: int, login: str, member_id: str, at: float) -> None:
        self.db.insert(
            "github_identities",
            {
                "project_id": project_id,
                "github_id": github_id,
                "login": login,
                "member_id": member_id,
                "created_at": at,
            },
        )

    def update_login(self, project_id: str, github_id: int, login: str) -> None:
        self.db.execute(
            "UPDATE github_identities SET login = ? WHERE project_id = ? AND github_id = ?",
            (login, project_id, github_id),
        )


class Webhooks(_Repo):
    def upsert(self, project_id: str, channel: str, url: str, min_severity: str, at: float) -> None:
        self.db.execute(
            "INSERT INTO webhooks (project_id, channel, url, min_severity, created_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (project_id, channel) DO UPDATE SET url = excluded.url, min_severity = excluded.min_severity",
            (project_id, channel, url, min_severity, at),
        )

    def get(self, project_id: str, channel: str) -> Row | None:
        return self.db.one("SELECT * FROM webhooks WHERE project_id = ? AND channel = ?", (project_id, channel))

    def in_project(self, project_id: str) -> list[Row]:
        return self.db.all("SELECT * FROM webhooks WHERE project_id = ? ORDER BY channel", (project_id,))

    def delete(self, project_id: str, channel: str) -> int:
        return self.db.execute("DELETE FROM webhooks WHERE project_id = ? AND channel = ?", (project_id, channel))


class Warnings(_Repo):
    """Warnings an agent was shown before an edit (a check that warned or refused)."""

    def insert(self, values: Mapping[str, object]) -> int:
        return self.db.insert("warnings", dict(values))

    def latest(self, project_id: str, dedupe_key: str, since: float) -> int | None:
        found = self.db.scalar(
            "SELECT id FROM warnings WHERE project_id = ? AND dedupe_key = ? AND created_at > ? ORDER BY id DESC",
            (project_id, dedupe_key, since),
        )
        return int(found) if found is not None else None

    def get(self, project_id: str, warning_id: int) -> Row | None:
        return self.db.one("SELECT * FROM warnings WHERE project_id = ? AND id = ?", (project_id, warning_id))

    def counts_since(self, project_id: str, since: float) -> dict[str, int]:
        rows = self.db.all(
            "SELECT kind, COUNT(*) AS n FROM warnings WHERE project_id = ? AND created_at > ? GROUP BY kind",
            (project_id, since),
        )
        return {str(r["kind"]): int(r["n"]) for r in rows}

    def since(self, project_id: str, since: float) -> list[Row]:
        """Warnings shown since *since*, with the warned member's name."""
        return self.db.all(
            "SELECT w.*, m.name AS member_name FROM warnings w JOIN members m ON m.id = w.member_id "
            "WHERE w.project_id = ? AND w.created_at > ? ORDER BY w.id",
            (project_id, since),
        )

    def for_member(self, project_id: str, member_id: str, since: float, limit: int) -> list[Row]:
        return self.db.all(
            "SELECT * FROM warnings WHERE project_id = ? AND member_id = ? AND created_at > ? "
            "ORDER BY created_at DESC LIMIT ?",
            (project_id, member_id, since, limit),
        )


class Feedback(_Repo):
    """What people said about warnings: useful or not, and why."""

    def upsert(self, values: Mapping[str, object]) -> None:
        self.db.execute(
            "INSERT INTO feedback (project_id, member_id, ref, kind, useful, reason, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (project_id, member_id, ref) DO UPDATE SET "
            "useful = excluded.useful, reason = excluded.reason, created_at = excluded.created_at",
            tuple(values[k] for k in ("project_id", "member_id", "ref", "kind", "useful", "reason", "created_at")),
        )

    def since(self, project_id: str, since: float) -> list[Row]:
        return self.db.all(
            "SELECT f.*, m.name AS member_name FROM feedback f JOIN members m ON m.id = f.member_id "
            "WHERE f.project_id = ? AND f.created_at > ? ORDER BY f.created_at DESC",
            (project_id, since),
        )

    def refs_of(self, project_id: str, member_id: str, refs: Sequence[str]) -> dict[str, bool]:
        if not refs:
            return {}
        rows = self.db.all(
            "SELECT ref, useful FROM feedback WHERE project_id = ? AND member_id = ? "
            f"AND ref IN ({placeholders(refs)})",
            (project_id, member_id, *refs),
        )
        return {str(r["ref"]): bool(r["useful"]) for r in rows}


class Mutes(_Repo):
    """What a member asked not to be warned about, until when."""

    def insert(self, values: Mapping[str, object]) -> int:
        return self.db.insert("mutes", dict(values))

    def active(self, project_id: str, member_id: str, now: float) -> list[Row]:
        return self.db.all(
            "SELECT * FROM mutes WHERE project_id = ? AND member_id = ? AND ends_at > ? ORDER BY id",
            (project_id, member_id, now),
        )

    def delete(self, project_id: str, member_id: str, mute_id: int | None = None) -> int:
        """Remove one of the member's mutes (*mute_id*), or all of them; returns how many."""
        if mute_id is None:
            return self.db.execute("DELETE FROM mutes WHERE project_id = ? AND member_id = ?", (project_id, member_id))
        return self.db.execute(
            "DELETE FROM mutes WHERE project_id = ? AND member_id = ? AND id = ?", (project_id, member_id, mute_id)
        )


class Lifecycle(_Repo):
    """Data that leaves: activity older than a project's retention, and everything about a forgotten member.

    Deletes run children first (claims before intents, intents before sessions) so foreign keys hold.
    """

    def prune(self, project_id: str, cutoff: float) -> dict[str, int]:
        p = (project_id, cutoff)
        gone = {
            "edits": self.db.execute("DELETE FROM edits WHERE project_id = ? AND created_at < ?", p),
            "notifications": self.db.execute("DELETE FROM notifications WHERE project_id = ? AND created_at < ?", p),
            "events": self.db.execute("DELETE FROM events WHERE project_id = ? AND created_at < ?", p),
            "warnings": self.db.execute("DELETE FROM warnings WHERE project_id = ? AND created_at < ?", p),
            "feedback": self.db.execute("DELETE FROM feedback WHERE project_id = ? AND created_at < ?", p),
            "mutes": self.db.execute("DELETE FROM mutes WHERE project_id = ? AND ends_at < ?", p),
            "workspaces": self.db.execute("DELETE FROM workspaces WHERE project_id = ? AND updated_at < ?", p),
            "claims": self.db.execute(
                "DELETE FROM claims WHERE project_id = ? AND COALESCE(released_at, expires_at) < ?", p
            ),
        }
        gone["intents"] = self.db.execute(
            "DELETE FROM intents WHERE project_id = ? AND updated_at < ? AND status IN ('done', 'abandoned') "
            "AND NOT EXISTS (SELECT 1 FROM claims c WHERE c.intent_id = intents.id)",
            p,
        )
        self.db.execute(
            "UPDATE sessions SET focus = NULL WHERE project_id = ? AND status = 'ended' AND last_seen < ?", p
        )
        gone["sessions"] = self.db.execute(
            "DELETE FROM sessions WHERE project_id = ? AND status = 'ended' AND last_seen < ? "
            "AND NOT EXISTS (SELECT 1 FROM intents i WHERE i.session_id = sessions.id) "
            "AND NOT EXISTS (SELECT 1 FROM claims c WHERE c.session_id = sessions.id) "
            "AND NOT EXISTS (SELECT 1 FROM edits e WHERE e.session_id = sessions.id) "
            "AND NOT EXISTS (SELECT 1 FROM notifications n WHERE n.session_id = sessions.id)",
            p,
        )
        return {k: v for k, v in gone.items() if v}

    def member_rows(self, project_id: str, member_id: str) -> dict[str, list[Row]]:
        """Everything stored about one member, for an export."""
        q = (project_id, member_id)
        out = {
            table: self.db.all(f"SELECT * FROM {table} WHERE project_id = ? AND member_id = ?", q)
            for table in (
                "sessions",
                "intents",
                "claims",
                "edits",
                "notifications",
                "decisions",
                "workspaces",
                "warnings",
                "feedback",
                "mutes",
            )
        }
        name = self.db.scalar("SELECT name FROM members WHERE id = ?", (member_id,))
        out["events"] = self.db.all(
            "SELECT * FROM events WHERE project_id = ? AND actor = ? ORDER BY id", (project_id, name)
        )
        return out

    def project_rows(self, project_id: str) -> dict[str, list[Row]]:
        """Everything a project holds except secrets (token and join code hashes), for an admin's export."""
        out = {
            table: self.db.all(f"SELECT * FROM {table} WHERE project_id = ?", (project_id,))
            for table in (
                "sessions",
                "intents",
                "claims",
                "edits",
                "deps",
                "notifications",
                "decisions",
                "events",
                "workspaces",
                "warnings",
                "feedback",
                "mutes",
            )
        }
        out["members"] = self.db.all(
            "SELECT id, name, role, created_at, revoked_at FROM members WHERE project_id = ?", (project_id,)
        )
        return out

    def forget(self, project_id: str, member_id: str, name: str, new_name: str) -> dict[str, int]:
        """Delete what *member_id* did and was told; their decisions stay, credited to *new_name*."""
        q = (project_id, member_id)
        gone: dict[str, int] = {}
        for table in ("claims", "edits", "notifications", "warnings", "feedback", "mutes", "workspaces"):
            gone[table] = self.db.execute(f"DELETE FROM {table} WHERE project_id = ? AND member_id = ?", q)
        self.db.execute("DELETE FROM github_identities WHERE member_id = ?", (member_id,))
        self.db.execute(  # any claim still tied to one of their intents, before the intents go
            "DELETE FROM claims WHERE intent_id IN (SELECT id FROM intents WHERE project_id = ? AND member_id = ?)", q
        )
        gone["intents"] = self.db.execute("DELETE FROM intents WHERE project_id = ? AND member_id = ?", q)
        self.db.execute(
            "UPDATE notifications SET session_id = NULL WHERE session_id IN "
            "(SELECT id FROM sessions WHERE project_id = ? AND member_id = ?)",
            q,
        )
        self.db.execute(
            "UPDATE edits SET session_id = NULL WHERE session_id IN "
            "(SELECT id FROM sessions WHERE project_id = ? AND member_id = ?)",
            q,
        )
        gone["sessions"] = self.db.execute("DELETE FROM sessions WHERE project_id = ? AND member_id = ?", q)
        gone["events"] = self.db.execute("DELETE FROM events WHERE project_id = ? AND actor = ?", (project_id, name))
        # what they wrote to others: messages, and their name inside other events
        sent = [
            int(r["id"])
            for r in self.db.all(
                "SELECT id, ref FROM notifications WHERE project_id = ? AND kind IN ('message', 'handoff_request')",
                (project_id,),
            )
            if isinstance(r["ref"], dict) and name in (r["ref"].get("from"), r["ref"].get("by"))
        ]
        if sent:
            gone["notifications"] += self.db.execute(
                f"DELETE FROM notifications WHERE id IN ({placeholders(sent)})", tuple(sent)
            )
        # the name as a whole word, also inside text such as "sara edited compute_tax"
        word = re.compile(rf"(?<![\w.-]){re.escape(name)}(?![\w-])")
        for row in self.db.all("SELECT id, payload FROM events WHERE project_id = ?", (project_id,)):
            text = json.dumps(row["payload"])
            if word.search(text):
                scrubbed = json.loads(word.sub(new_name, text))
                self.db.update("events", "id", row["id"], {"payload": scrubbed})
        self.db.update("members", "id", member_id, {"name": new_name})
        return {k: v for k, v in gone.items() if v}


class Store:
    """All repositories over one database, plus its transaction boundary."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.projects = Projects(db)
        self.members = Members(db)
        self.sessions = Sessions(db)
        self.intents = Intents(db)
        self.claims = Claims(db)
        self.edits = Edits(db)
        self.deps = Deps(db)
        self.notifications = Notifications(db)
        self.decisions = Decisions(db)
        self.events = Events(db)
        self.workspaces = Workspaces(db)
        self.github_pulls = GitHubPulls(db)
        self.github_identities = GitHubIdentities(db)
        self.webhooks = Webhooks(db)
        self.warnings = Warnings(db)
        self.feedback = Feedback(db)
        self.mutes = Mutes(db)
        self.lifecycle = Lifecycle(db)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        with self.db.transaction():
            yield


def as_row(record: Mapping[str, Any]) -> Row:
    """A plain mutable copy of a record (for building derived payloads)."""
    return dict(record)
