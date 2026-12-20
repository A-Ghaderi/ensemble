"""Workspaces: each checkout's unmerged work, reported by ``ensemble daemon``, and the merge
conflicts it is heading for."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from ...domain import FILE_CHANGE_STATUSES
from ...paths import normalize_path
from ..errors import InvalidInput, NotFound
from ..merges import describe_lines, predict
from ..records import (
    FileChange,
    MemberRecord,
    MergeRisk,
    WorkingChange,
    WorkspaceRecord,
    WorkspaceReportResult,
)
from ..tokens import new_id
from .context import ServiceContext, clean_symbols
from .notifications import NotificationService

WORKSPACE_TTL: Final = 14 * 24 * 3600.0
"""A workspace not reported for this long is ignored (its checkout is probably gone)."""
REMINDER_WINDOW: Final = 7 * 24 * 3600.0
"""A predicted conflict is announced once per this window, not on every report."""
MAX_FILES: Final = 2000
MAX_RANGES: Final = 200
KEY = re.compile(r"^[A-Za-z0-9._:-]{1,100}$")


def _clean_ranges(raw: object) -> list[list[int]]:
    if not isinstance(raw, Sequence):
        raise InvalidInput("ranges must be a list of [start, end] pairs")
    out: list[list[int]] = []
    for item in raw:
        if (
            not isinstance(item, Sequence)
            or len(item) != 2
            or not all(isinstance(v, int) and not isinstance(v, bool) for v in item)
            or not 1 <= item[0] <= item[1]
        ):
            raise InvalidInput("each range must be [start, end] with 1 <= start <= end")
        out.append([item[0], item[1]])
    return sorted(out)[:MAX_RANGES]


def clean_files(raw: Mapping[str, Mapping[str, Any]]) -> dict[str, FileChange]:
    if len(raw) > MAX_FILES:
        raise InvalidInput(f"at most {MAX_FILES} files per workspace report")
    files: dict[str, FileChange] = {}
    for raw_path, change in raw.items():
        path = normalize_path(raw_path)
        if not path:
            continue
        status = change.get("status", "modified")
        if status not in FILE_CHANGE_STATUSES:
            raise InvalidInput(f"file status must be one of {', '.join(FILE_CHANGE_STATUSES)}")
        files[path] = {
            "status": status,
            "ranges": _clean_ranges(change.get("ranges", [])),
            "symbols": clean_symbols(change.get("symbols")),
            "base_blob": _blob(change.get("base_blob")),
            "blob": _blob(change.get("blob")),
        }
        tip_blob = _blob(change.get("tip_blob"))
        if tip_blob and status == "modified":
            files[path]["tip_blob"] = tip_blob
            files[path]["tip_ranges"] = _clean_ranges(change.get("tip_ranges") or [])
    return files


def _blob(value: object) -> str | None:
    return value[:64] if isinstance(value, str) and value else None


class WorkspaceService:
    def __init__(self, ctx: ServiceContext, notifications: NotificationService) -> None:
        self.ctx = ctx
        self.store = ctx.store
        self.listeners: list[Callable[[str], None]] = []
        """Called with the project id whenever a workspace is reported or removed (e.g. to re-review PRs:
        reports are too frequent for the event log)."""
        self.notifications = notifications

    def recent(self, project_id: str) -> list[WorkspaceRecord]:
        """Workspaces reported within :data:`WORKSPACE_TTL`, most recent first."""
        return self.store.workspaces.updated_since(project_id, self.ctx.now() - WORKSPACE_TTL)

    def report(
        self,
        actor: MemberRecord,
        key: str,
        *,
        files: Mapping[str, Mapping[str, Any]],
        host: str = "",
        root: str = "",
        branch: str | None = None,
        base_ref: str | None = None,
        base_commit: str | None = None,
        head: str | None = None,
    ) -> WorkspaceReportResult:
        """Replace the workspace's unmerged changes, and announce newly predicted conflicts to both sides."""
        if not KEY.match(key):
            raise InvalidInput("workspace key must be 1-100 chars of letters, digits, '.', '_', ':', '-'")
        values = {
            "host": host[:200],
            "root": root[:1000],
            "branch": branch,
            "base_ref": base_ref,
            "base_commit": base_commit,
            "head": head,
            "files": dict(clean_files(files)),
            "updated_at": self.ctx.now(),
        }
        workspace_id = self.store.workspaces.upsert(actor["project_id"], actor["id"], key, values, new_id("wsp"))
        workspace = self.store.workspaces.get(workspace_id)
        if workspace is None:
            raise NotFound("workspace not found")
        others = [w for w in self.recent(actor["project_id"]) if w["id"] != workspace_id]
        risks = predict(workspace, others)
        notified = self._announce(workspace, {w["id"]: w for w in others}, risks)
        self._changed(actor["project_id"])
        return {"workspace": workspace, "risks": risks, "notified": notified}

    def risks(self, actor: MemberRecord) -> list[MergeRisk]:
        """Conflicts predicted for all of the actor's workspaces."""
        everyone = self.recent(actor["project_id"])
        mine = [w for w in everyone if w["member_id"] == actor["id"]]
        risks: list[MergeRisk] = []
        for workspace in mine:
            risks += predict(workspace, everyone)
        return risks

    def remove(self, actor: MemberRecord, key: str) -> int:
        removed = self.store.workspaces.delete(actor["project_id"], actor["id"], key)
        if removed:
            self._changed(actor["project_id"])
        return removed

    def _changed(self, project_id: str) -> None:
        for listener in self.listeners:
            listener(project_id)

    def working_changes(
        self, project_id: str, path: str, *, exclude_member: str, exclude_root: str | None
    ) -> list[WorkingChange]:
        """Other checkouts' unmerged changes to *path*. The caller's own checkout is excluded: its
        root when known, otherwise every workspace of the member."""
        out: list[WorkingChange] = []
        for workspace in self.recent(project_id):
            own = workspace["member_id"] == exclude_member and (
                exclude_root is None or workspace["root"] == exclude_root
            )
            change = workspace["files"].get(path)
            if own or change is None:
                continue
            out.append(
                {
                    "member_id": workspace["member_id"],
                    "member_name": workspace["member_name"],
                    "workspace_id": workspace["id"],
                    "branch": workspace["branch"],
                    "status": change["status"],
                    "symbols": change["symbols"],
                    "ranges": change["ranges"],
                    "updated_at": workspace["updated_at"],
                }
            )
        return out

    def _announce(
        self, workspace: WorkspaceRecord, others: Mapping[str, WorkspaceRecord], risks: Sequence[MergeRisk]
    ) -> int:
        """Notify both sides of each high-severity risk, once per :data:`REMINDER_WINDOW`."""
        project_id = workspace["project_id"]
        created = 0
        for risk in risks:
            if risk["severity"] != "high":
                continue
            other = others[risk["workspace_id"]]
            pair = ":".join(sorted((workspace["id"], other["id"])))
            dedupe = f"merge:{pair}:{risk['path']}:{risk['kind']}"
            reverse = next((r for r in predict(other, [workspace]) if r["path"] == risk["path"]), None)
            sides = [(workspace, risk)] + (
                [(other, reverse)] if reverse and other["member_id"] != workspace["member_id"] else []
            )
            new = 0
            for side, view in sides:
                theirs_name = "your other checkout" if view["member_id"] == side["member_id"] else view["member"]
                new += self.notifications.notify(
                    project_id,
                    member_id=side["member_id"],
                    kind="merge_risk",
                    severity="high",
                    title=f"Merge conflict ahead in `{risk['path']}` with {theirs_name}",
                    body=view["message"]
                    + " Coordinate now: agree who merges first, or build on top of the other branch.",
                    ref={
                        "path": risk["path"],
                        "kind": view["kind"],
                        "confidence": view["confidence"],
                        "workspace_id": view["workspace_id"],
                        "branch": view["branch"],
                        "mine": describe_lines(view["mine"]),
                        "theirs": describe_lines(view["theirs"]),
                    },
                    dedupe=dedupe,
                    dedupe_window=REMINDER_WINDOW,
                )
            if new:
                created += new
                self.ctx.emit(
                    project_id,
                    "merge.predicted",
                    workspace["member_name"],
                    {
                        "path": risk["path"],
                        "kind": risk["kind"],
                        "confidence": risk["confidence"],
                        "members": [workspace["member_name"], other["member_name"]],
                        "branches": [workspace["branch"], other["branch"]],
                    },
                )
        return created
