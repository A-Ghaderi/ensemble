"""Edits as they happen: pre-edit checks, recording edits (and the import graph), and their impact."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Final

from ...domain import EXTERNAL_EDIT_TOOL, Severity, severity_rank
from ...paths import any_symbol_overlap, matches, normalize_path, symbols_overlap
from ..conflicts import Conflict, decide, evaluate, owned_by, render_context
from ..errors import InvalidInput
from ..records import (
    CheckBatchResult,
    CheckResultDict,
    ClaimRecord,
    ConflictDict,
    DependentActivity,
    EditRecord,
    FileHistory,
    MemberRecord,
    RecordEditResult,
    SessionRecord,
)
from ..settings import ProjectSettings
from ..tokens import new_id
from .context import MAX_SYMBOLS_PER_CHECK, ServiceContext, require_path
from .notifications import NotificationService
from .workspaces import WorkspaceService

MAX_BATCH_PATHS: Final = 500
MAX_IMPORTS: Final = 200
HISTORY_EDITS: Final = 30
EVENT_CONFLICTS: Final = 5

AgentEditHook = Callable[[MemberRecord, SessionRecord, str, list[str], Sequence[str] | None], None]
WarningLog = Callable[[MemberRecord, str | None, str, Sequence[ConflictDict]], str]
NoiseFilter = Callable[[MemberRecord, str, list[Conflict]], list[Conflict]]
"""Records a warning shown before an edit; returns its reference (``w12``) for feedback."""


def _symbols(raw: Sequence[str] | None) -> list[str]:
    return [s for s in raw or () if s][:MAX_SYMBOLS_PER_CHECK]


class _ImpactTargets:
    """Who should hear about an edit: at most one entry per member, keeping the most severe reason."""

    def __init__(self, author: MemberRecord, session_id: str) -> None:
        self.author = author
        self.session_id = session_id
        self.by_member: dict[str, tuple[str | None, Severity, str]] = {}

    def add(self, member_id: str, session_id: str | None, severity: Severity, reason: str) -> None:
        if member_id == self.author["id"] and session_id == self.session_id:
            return
        current = self.by_member.get(member_id)
        if current is None or severity_rank(severity) > severity_rank(current[1]):
            self.by_member[member_id] = (session_id, severity, reason)


def rate_hint(ref: str) -> str:
    return f"(Ensemble warning {ref}: if it turns out wrong or not useful, say so with the rate_warning tool.)"


class ActivityService:
    def __init__(
        self,
        ctx: ServiceContext,
        notifications: NotificationService,
        workspaces: WorkspaceService,
        on_agent_edit: AgentEditHook | None = None,
        *,
        warnings: WarningLog | None = None,
        noise: NoiseFilter | None = None,
    ) -> None:
        self.ctx = ctx
        self.store = ctx.store
        self.notifications = notifications
        self.workspaces = workspaces
        self.on_agent_edit = on_agent_edit
        """Told of every edit an agent makes (inferred intents)."""
        self.warnings = warnings
        self.noise = noise
        """Drops conflicts the member muted or the team quieted (``noise.py``)."""

    # ------------------------------------------------------------------ checks

    def check(
        self,
        actor: MemberRecord,
        path: str,
        symbols: Sequence[str] | None = None,
        session_id: str | None = None,
        *,
        notify: bool = True,
    ) -> CheckResultDict:
        """Decide whether *actor* may edit *path* now. With *notify*, a denied attempt tells the holder."""
        project_id = actor["project_id"]
        session = self.ctx.own_session(actor, session_id)
        path = require_path(path)
        wanted = _symbols(symbols)
        settings = self.ctx.settings(project_id)
        claims = self.ctx.active_claims(project_id)
        result = evaluate(
            path=path,
            symbols=wanted,
            member_id=actor["id"],
            session_id=session_id,
            policy=settings.policy,
            claims=claims,
            edits=self._recent_edits(project_id, settings, path),
            intents=self.ctx.declared_intents(project_id),
            dependent_activity=self._dependent_activity(project_id, path, claims, settings),
            now=self.ctx.now(),
            working_changes=self.workspaces.working_changes(
                project_id, path, exclude_member=actor["id"], exclude_root=session["cwd"] if session else None
            ),
        )
        if self.noise is not None and result.conflicts:
            kept = self.noise(actor, path, result.conflicts)
            if len(kept) != len(result.conflicts):
                result.conflicts = kept
                result.decision = decide(kept, settings.policy)
                result.context = render_context(result)
        summary = {
            "path": path,
            "session_id": session_id,
            "conflicts": [c.to_dict() for c in result.conflicts[:EVENT_CONFLICTS]],
        }
        if notify and result.decision == "deny":
            for conflict in result.conflicts:
                if conflict.severity == "block" and conflict.claim_id:
                    self._tell_blocking_holder(actor, path, conflict.claim_id)
            self.ctx.emit(project_id, "conflict.blocked", actor["name"], summary)
        elif result.decision == "warn" and any(
            severity_rank(c.severity) >= severity_rank("high") for c in result.conflicts
        ):
            self.ctx.emit(project_id, "conflict.warned", actor["name"], summary)
        out = result.to_dict()
        if notify and self.warnings is not None and result.decision in ("warn", "deny") and result.conflicts:
            ref = self.warnings(actor, session_id, path, [c.to_dict() for c in result.conflicts])
            out["ref"] = ref
            out["context"] = (out["context"] + "\n" if out["context"] else "") + rate_hint(ref)
        return out

    def check_batch(self, actor: MemberRecord, paths: Sequence[str], session_id: str | None = None) -> CheckBatchResult:
        """Look-ahead checks for many paths (no notifications: nothing was attempted)."""
        if len(paths) > MAX_BATCH_PATHS:
            raise InvalidInput(f"at most {MAX_BATCH_PATHS} paths per batch")
        normalized = [p for p in (normalize_path(raw) for raw in paths) if p]
        return {"results": {p: self.check(actor, p, (), session_id, notify=False) for p in normalized}}

    def _tell_blocking_holder(self, actor: MemberRecord, path: str, claim_id: str) -> None:
        holder = self.store.claims.get(claim_id)
        if holder is None or holder["member_id"] == actor["id"]:
            return
        self.notifications.notify(
            actor["project_id"],
            member_id=holder["member_id"],
            kind="blocked_attempt",
            severity="info",
            title=f"{actor['name']}'s agent was blocked from editing `{path}` (your exclusive claim)",
            body="If you're done with it, release the claim so they can proceed.",
            ref={"path": path, "claim_id": claim_id, "by": actor["name"]},
            dedupe=f"blocked:{claim_id}:{actor['id']}",
        )

    # ------------------------------------------------------------------ edits

    def record_edit(
        self,
        actor: MemberRecord,
        session_id: str,
        path: str,
        symbols: Sequence[str] | None = None,
        tool: str | None = None,
        lines_added: int = 0,
        lines_removed: int = 0,
        imports: Sequence[str] | None = None,
        signatures: Sequence[str] | None = None,
    ) -> RecordEditResult:
        """Record a completed edit: renew the session's lease on the file, update the import graph,
        and tell people whose work it affects."""
        project_id = actor["project_id"]
        session = self.ctx.require_own_session(actor, session_id)
        path = require_path(path)
        changed = _symbols(symbols)
        settings = self.ctx.settings(project_id)
        now = self.ctx.now()
        with self.store.transaction():
            edit_id = self.store.edits.insert(
                {
                    "project_id": project_id,
                    "member_id": actor["id"],
                    "session_id": session_id,
                    "path": path,
                    "symbols": changed,
                    "tool": tool,
                    "lines_added": max(0, int(lines_added or 0)),
                    "lines_removed": max(0, int(lines_removed or 0)),
                    "created_at": now,
                }
            )
            if imports is not None:
                targets = {normalize_path(i) for i in imports} - {"", path}
                self.store.deps.upsert(project_id, path, sorted(targets)[:MAX_IMPORTS], now)
            self._renew_lease(actor, session_id, path, session["focus"], now + settings.auto_claim_ttl)
            self.store.sessions.update(session_id, {"last_seen": now, "status": "active"})
        by_agent = tool != EXTERNAL_EDIT_TOOL
        notified = self._notify_impact(actor, session_id, path, changed, settings, by_agent=by_agent)
        if by_agent and self.on_agent_edit is not None:
            self.on_agent_edit(actor, session, path, changed, signatures)
        self.ctx.emit(
            project_id,
            "edit",
            actor["name"],
            {
                "session_id": session_id,
                "path": path,
                "symbols": changed,
                "tool": tool,
                "lines_added": lines_added,
                "lines_removed": lines_removed,
            },
        )
        return {
            "edit": {"id": edit_id, "path": path, "symbols": changed, "created_at": now},
            "notifications_created": notified,
        }

    def _renew_lease(
        self, actor: MemberRecord, session_id: str, path: str, focus: str | None, expires_at: float
    ) -> None:
        """Editing a file implicitly (re)claims it, softly, for a while."""
        now = self.ctx.now()
        existing = self.store.claims.live_auto_claim(session_id, path, now)
        if existing:
            self.store.claims.extend(existing, expires_at)
            return
        self.store.claims.insert(
            id=new_id("clm"),
            project_id=actor["project_id"],
            member_id=actor["id"],
            session_id=session_id,
            intent_id=None,
            pattern=path,
            symbol=None,
            mode="soft",
            source="auto",
            reason=focus,
            created_at=now,
            expires_at=expires_at,
        )

    def _notify_impact(
        self,
        actor: MemberRecord,
        session_id: str,
        path: str,
        symbols: list[str],
        settings: ProjectSettings,
        *,
        by_agent: bool = True,
    ) -> int:
        """Tell people whose in-flight work touches *path* (or depends on it) that it just changed."""
        project_id = actor["project_id"]
        targets = _ImpactTargets(actor, session_id)
        claims = self.ctx.active_claims(project_id)
        for claim in claims:
            if owned_by(claim, session_id, actor["id"]) or not matches(claim["pattern"], path):
                continue
            held = claim["symbol"]
            overlap = not held or not symbols or any(symbols_overlap(held, s) for s in symbols)
            article = "an" if claim["mode"] == "exclusive" else "a"
            targets.add(
                claim["member_id"],
                claim["session_id"],
                "high" if overlap and claim["source"] != "auto" else "medium",
                f"you have {article} {claim['mode']} claim on `{claim['pattern']}`",
            )
        for edit in self._recent_edits(project_id, settings, path):
            if edit["session_id"] == session_id:
                continue
            severity: Severity = "high" if any_symbol_overlap(symbols, edit["symbols"]) else "medium"
            targets.add(edit["member_id"], edit["session_id"], severity, "you edited this file recently")
        for intent in self.ctx.declared_intents(project_id):
            if intent["session_id"] != session_id and any(matches(p, path) for p in intent["scope"]):
                targets.add(
                    intent["member_id"],
                    intent["session_id"],
                    "medium",
                    f'it is in scope of your intent "{intent["title"]}"',
                )
        for dependent in self.store.deps.dependents_of(project_id, path):
            for claim in claims:
                if claim["session_id"] != session_id and matches(claim["pattern"], dependent):
                    targets.add(
                        claim["member_id"],
                        claim["session_id"],
                        "low",
                        f"`{dependent}` (which you're working on) imports it",
                    )

        which = f" ({', '.join(symbols[:3])})" if symbols else ""
        created = 0
        for member_id, (target_session, severity, reason) in targets.by_member.items():
            if member_id == actor["id"]:
                who = "Your other agent session" if by_agent else "You (outside your agent)"
            else:
                who = f"{actor['name']}'s agent" if by_agent else f"{actor['name']} (outside a coding agent)"
            created += self.notifications.notify(
                project_id,
                member_id=member_id,
                session_id=target_session,
                kind="edit_impact",
                severity=severity,
                title=f"{who} changed `{path}`{which}",
                body=f"Relevant because {reason}. Re-read `{path}` before relying on it or editing it.",
                ref={"path": path, "symbols": symbols, "by": actor["name"], "session_id": session_id},
                dedupe=f"edit:{session_id}:{path}:{member_id}",
            )
        return created

    # ------------------------------------------------------------------ reads

    def dependents(self, project_id: str, path: str) -> list[str]:
        """Files whose recorded imports include *path*."""
        return self.store.deps.dependents_of(project_id, normalize_path(path))

    def file_history(self, project_id: str, path: str) -> FileHistory:
        path = normalize_path(path)
        return {
            "path": path,
            "claims": [c for c in self.ctx.active_claims(project_id) if matches(c["pattern"], path)],
            "recent_edits": self.store.edits.latest_for_path(project_id, path, HISTORY_EDITS),
            "intents": [
                i
                for i in self.ctx.intents_with_status(project_id, ("active", "blocked", "paused"))
                if any(matches(p, path) for p in i["scope"])
            ],
            "dependents": self.store.deps.dependents_of(project_id, path),
            "imports": self.store.deps.imports_of(project_id, path),
        }

    def _recent_edits(self, project_id: str, settings: ProjectSettings, path: str) -> list[EditRecord]:
        return self.store.edits.since(project_id, self.ctx.now() - settings.recent_edit_window, path)

    def _dependent_activity(
        self, project_id: str, path: str, claims: list[ClaimRecord], settings: ProjectSettings
    ) -> list[DependentActivity]:
        """Live work (claims, recent edits) on files that import *path*."""
        found: list[DependentActivity] = []
        for dependent in self.store.deps.dependents_of(project_id, path):
            found += [
                {
                    "path": dependent,
                    "member_id": c["member_id"],
                    "member_name": c["member_name"],
                    "session_id": c["session_id"],
                    "kind": "claim",
                    "at": c["created_at"],
                }
                for c in claims
                if matches(c["pattern"], dependent)
            ]
            found += [
                {
                    "path": dependent,
                    "member_id": e["member_id"],
                    "member_name": e["member_name"],
                    "session_id": e["session_id"],
                    "kind": "edit",
                    "at": e["created_at"],
                }
                for e in self._recent_edits(project_id, settings, dependent)
            ]
        return found
