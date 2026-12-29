"""Edits as they happen: pre-edit checks, recording edits (and the import graph), and their impact."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from ...domain import EXTERNAL_EDIT_TOOL, Severity, severity_rank
from ...humanize import ago
from ...paths import any_symbol_overlap, is_test_file, matches, normalize_path, symbols_overlap
from ...untrusted import code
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
MAX_INTERFACE: Final = 10
INTERFACE_WINDOW: Final = 24 * 3600.0
"""How long a change to a file's interface is news to someone who starts working on a file importing it."""

AgentEditHook = Callable[[MemberRecord, SessionRecord, str, list[str], Sequence[str] | None], None]
WarningLog = Callable[[MemberRecord, str | None, str, Sequence[ConflictDict]], tuple[str, bool]]
"""Records a warning shown before an edit; returns its reference (``w12``) for feedback, and whether it
is new to the session (a repeat with nothing new is not shown again)."""
NoiseFilter = Callable[[MemberRecord, str, list[Conflict]], list[Conflict]]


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


def _interface(raw: Sequence[Mapping[str, Any]] | None) -> list[dict[str, str | None]]:
    out: list[dict[str, str | None]] = []
    for c in raw or ():
        symbol = str(c.get("symbol") or "")
        if symbol:
            after = c.get("after")
            kind = c.get("kind") or ("removed" if after is None else "changed")
            if kind == "removed":
                after = None
            out.append(
                {
                    "symbol": symbol,
                    "kind": str(kind),
                    "before": str(c.get("before") or ""),
                    "after": None if after is None else str(after),
                }
            )
    if not any(c["kind"] != "added" for c in out):
        return []  # adding a function breaks nobody
    return out[:MAX_INTERFACE]


def _kind(c: Mapping[str, Any]) -> str:
    return str(c.get("kind") or ("removed" if c.get("after") is None else "changed"))


def describe_interface(changes: Sequence[Mapping[str, Any]], limit: int = 3) -> str:
    """``def ago(ts)`` was removed or renamed; ``def a(x)`` is now ``def a(x, y)``; it added ``def b()``."""
    parts = []
    shown = [c for c in changes if _kind(c) != "added"]
    for c in shown[:limit]:
        if _kind(c) == "removed":
            was = f" (it was {code(c['before'])})" if c.get("before") else ""
            parts.append(f"{code(c['symbol'])} is removed or renamed{was}")
        elif c.get("before") and c.get("after"):
            parts.append(f"{code(c['before'])} becomes {code(c['after'])}")
        else:
            parts.append(f"the signature of {code(c['symbol'])} changes")
    more = f" (and {len(shown) - limit} more)" if len(shown) > limit else ""
    added = [c for c in changes if _kind(c) == "added" and c.get("after")]
    new = f"; the same change adds {', '.join(code(c['after']) for c in added[:3])}" if added else ""
    return "; ".join(parts) + more + new


def _interface_severity(changes: Sequence[Mapping[str, Any]]) -> Severity:
    return "high" if any(_kind(c) == "removed" for c in changes) else "medium"


def _advice(who: str, changes: Sequence[Mapping[str, Any]]) -> str:
    removed = [code(c["symbol"]) for c in changes if _kind(c) == "removed"]
    gone = f"Don't add new uses of {', '.join(removed[:3])}; " if removed else ""
    return (
        f"It is probably not on origin/main yet, so the old form still works there, until {who} lands. {gone}"
        f"ask {who} what replaces it (send_message) and build on that before you land. Git merges the two "
        "changes without a conflict, and the calls break."
    )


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
        claims = self._claims_without_own_quiet(actor, session_id, self.ctx.active_claims(project_id))
        live = self.ctx.intents_with_status(project_id)
        result = evaluate(
            path=path,
            symbols=wanted,
            member_id=actor["id"],
            session_id=session_id,
            policy=settings.policy,
            claims=claims,
            edits=self._without_own_quiet(actor, session_id, self._recent_edits(project_id, settings, path)),
            intents=[i for i in live if not i["implicit"]],
            work=live,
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
            ref, new = self.warnings(actor, session_id, path, [c.to_dict() for c in result.conflicts])
            out["ref"] = ref
            if not new and result.decision == "warn" and session_id:
                # this session was just told exactly this: say nothing until something changes
                out["decision"], out["context"], out["repeat_of"] = "allow", "", ref
                return out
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
        interface: Sequence[Mapping[str, Any]] | None = None,
        merging: bool = False,
        age: float = 0.0,
    ) -> RecordEditResult:
        """Record a completed edit: renew the session's lease on the file, update the import graph,
        and tell people whose work it affects. An edit *merging* (resolving a merge conflict) brings
        teammates' changes together rather than changing them, so it tells nobody that it did
        (measured: such edits were most of the irrelevant alarms of a benchmark sweep, 2026-12-23).
        *age*: the edit was made that many seconds ago (git sync records teammates' edits when it fetches
        them): it is dated then, and its lease runs from then."""
        project_id = actor["project_id"]
        session = self.ctx.require_own_session(actor, session_id)
        path = require_path(path)
        changed = _symbols(symbols)
        reshaped = _interface(interface)
        settings = self.ctx.settings(project_id)
        now = self.ctx.now()
        made = now - max(0.0, float(age or 0.0))
        imported: list[str] | None = None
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
                    "created_at": made,
                }
            )
            if imports is not None:
                imported = sorted({normalize_path(i) for i in imports} - {"", path})[:MAX_IMPORTS]
                self.store.deps.upsert(project_id, path, imported, now)
            if made + settings.auto_claim_ttl > now:
                self._renew_lease(actor, session_id, path, session["focus"], made + settings.auto_claim_ttl)
            if not age:  # a session seen now; a mirrored one's liveness comes from its snapshot
                self.store.sessions.update(session_id, {"last_seen": now, "status": "active"})
        by_agent = tool != EXTERNAL_EDIT_TOOL
        notified = 0 if merging else self._notify_impact(actor, session_id, path, changed, settings, by_agent=by_agent)
        if reshaped:
            notified += self._notify_interface(actor, session_id, path, reshaped, settings)
        if imported:
            notified += self._notify_importer(actor, session_id, path, imported)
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
                **({"imports": imported} if imported is not None else {}),
                **({"interface": reshaped} if reshaped else {}),
                **({"merging": True} if merging else {}),
            },
        )
        return {
            "edit": {"id": edit_id, "path": path, "symbols": changed, "created_at": made},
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
        recent = self._without_own_quiet(actor, session_id, self._recent_edits(project_id, settings, path))
        edited_by = {e["session_id"] for e in recent}
        for claim in claims:
            if owned_by(claim, session_id, actor["id"]) or not matches(claim["pattern"], path):
                continue
            if claim["member_id"] == actor["id"] and claim["source"] == "auto":
                continue  # their own other session's edits: the recent-edits check below covers an agent's
            if claim["source"] == "auto" and claim["session_id"] in edited_by:
                continue  # an edit lease of a recent edit: rated below, from what the edit changed
            held = claim["symbol"]
            overlap = not held or not symbols or any(symbols_overlap(held, s) for s in symbols)
            article = "an" if claim["mode"] == "exclusive" else "a"
            claimed: Severity = "high" if overlap else "medium"
            if claim["source"] == "auto":  # an edit lease: rated as the edit it stands for
                known = bool(held and symbols)
                claimed = "high" if known and overlap else ("low" if known or is_test_file(path) else "medium")
            targets.add(
                claim["member_id"],
                claim["session_id"],
                claimed,
                f"you have {article} {claim['mode']} claim on `{claim['pattern']}`",
            )
        for edit in recent:
            if edit["session_id"] == session_id:
                continue
            if edit["member_id"] == actor["id"] and edit["tool"] == EXTERNAL_EDIT_TOOL:
                continue  # their own editor: the person whose agent this is already knows what they typed
            same_code = any_symbol_overlap(symbols, edit["symbols"])
            # the same function: high. Other functions (known on both sides): low, git merges them, as the
            # check before an edit says. Unknown: medium. Tests are added side by side: low unless the same.
            severity: Severity = "high" if same_code else ("low" if same_code is False else "medium")
            if not same_code and is_test_file(path):
                severity = "low"
            targets.add(edit["member_id"], edit["session_id"], severity, "you edited this file recently")
        for intent in self.ctx.declared_intents(project_id):
            if owned_by(intent, session_id, actor["id"]):
                continue  # also one declared without a session (from a terminal): it is the whole member's
            if any(matches(p, path) for p in intent["scope"]):
                targets.add(
                    intent["member_id"],
                    intent["session_id"],
                    "medium",
                    f'it is in scope of your intent "{intent["title"]}"',
                )
        for dependent in self.store.deps.dependents_of(project_id, path):
            for claim in claims:
                if not owned_by(claim, session_id, actor["id"]) and matches(claim["pattern"], dependent):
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

    def _notify_interface(
        self,
        actor: MemberRecord,
        session_id: str,
        path: str,
        changes: list[dict[str, str | None]],
        settings: ProjectSettings,
    ) -> int:
        """Someone changed or removed public definitions in *path*: tell teammates working on files that
        import it (claims, recent edits, declared intents), since git will merge their calls silently."""
        project_id = actor["project_id"]
        dependents = self.store.deps.dependents_of(project_id, path)
        if not dependents:
            return 0
        targets = _ImpactTargets(actor, session_id)
        severity = _interface_severity(changes)
        claims = self.ctx.active_claims(project_id)
        intents = self.ctx.declared_intents(project_id)
        for dependent in dependents:
            for c in claims:
                if c["member_id"] != actor["id"] and matches(c["pattern"], dependent):
                    targets.add(c["member_id"], c["session_id"], severity, dependent)
            for e in self._recent_edits(project_id, settings, dependent):
                if e["member_id"] != actor["id"]:
                    targets.add(e["member_id"], e["session_id"], severity, dependent)
            for i in intents:
                if i["member_id"] != actor["id"] and any(matches(p, dependent) for p in i["scope"]):
                    targets.add(i["member_id"], i["session_id"], severity, dependent)
        names = ", ".join(code(c["symbol"]) for c in changes if c["kind"] != "added")
        keys = ",".join(str(c["symbol"]) for c in changes)
        created = 0
        for member_id, (target_session, level, dependent) in targets.by_member.items():
            created += self.notifications.notify(
                project_id,
                member_id=member_id,
                session_id=target_session,
                kind="edit_impact",
                severity=level,
                title=f"{actor['name']} is changing the interface of {names} in {code(path)}",
                body=(
                    f"{describe_interface(changes)}. {code(dependent)}, which you're working on, imports "
                    f"{code(path)}. {_advice(actor['name'], changes)}"
                ),
                ref={
                    "path": path,
                    "symbols": [str(c["symbol"]) for c in changes],
                    "by": actor["name"],
                    "session_id": session_id,
                    "dependent": dependent,
                    "interface": [dict(c) for c in changes],
                },
                dedupe=f"interface:{session_id}:{path}:{keys}:{member_id}",
            )
        return created

    def _notify_importer(self, actor: MemberRecord, session_id: str, path: str, imported: list[str]) -> int:
        """*path* imports files whose interface a teammate changed recently: tell the one editing *path*."""
        project_id = actor["project_id"]
        now = self.ctx.now()
        wanted = set(imported)
        latest: dict[str, tuple[str, str | None, float, list[dict[str, Any]]]] = {}
        for event in self.store.events.of_types(project_id, ["edit"], now - INTERFACE_WINDOW):
            payload = event["payload"] or {}
            target = payload.get("path")
            if target in wanted and payload.get("interface") and event["actor"] not in (None, actor["name"]):
                changer = (str(event["actor"]), payload.get("session_id"))
                latest[str(target)] = (*changer, event["created_at"], list(payload["interface"]))
        created = 0
        for target, (who, their_session, at, changes) in sorted(latest.items()):
            keys = ",".join(str(c.get("symbol")) for c in changes)
            changer_member = self.store.members.by_name(project_id, who)
            if changer_member is not None:  # and the one changing it: new code was written against the old one
                created += self.notifications.notify(
                    project_id,
                    member_id=changer_member["id"],
                    session_id=their_session,
                    kind="edit_impact",
                    severity="medium",
                    title=(
                        f"{actor['name']} is writing {code(path)}, which imports {code(target)}, whose interface "
                        "you're changing"
                    ),
                    body=(
                        f"Their code may be written against the current version of {code(target)}. Before you land, "
                        f"check {code(path)} works with your change (and its tests), or tell {actor['name']}."
                    ),
                    ref={"path": path, "by": actor["name"], "imports": target, "session_id": session_id},
                    dedupe=f"interface-user:{their_session}:{path}:{target}",
                    dedupe_window=INTERFACE_WINDOW,
                )
            created += self.notifications.notify(
                project_id,
                member_id=actor["id"],
                session_id=session_id,
                kind="edit_impact",
                severity=_interface_severity(changes),
                title=(
                    f"{who} is changing the interface of {code(target)} (seen {ago(at, now)}), and {code(path)} "
                    "imports it"
                ),
                body=f"{describe_interface(changes)}. {_advice(who, changes)}",
                ref={"path": target, "symbols": keys.split(","), "by": who, "dependent": path, "interface": changes},
                dedupe=f"interface-in:{session_id}:{target}:{keys}",
                dedupe_window=INTERFACE_WINDOW,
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

    def _own_elsewhere(self, actor: MemberRecord, session_id: str | None) -> set[str] | None:
        return self.ctx.own_sessions_elsewhere(actor["project_id"], actor["id"], session_id)

    def _without_own_quiet(
        self, actor: MemberRecord, session_id: str | None, edits: list[EditRecord]
    ) -> list[EditRecord]:
        """*edits* less those of the actor's own other sessions that need no word (see _own_elsewhere).
        The person's own editor stays: evaluate() handles it."""
        if not any(e["member_id"] == actor["id"] and e["session_id"] not in (session_id, None) for e in edits):
            return edits
        elsewhere = self._own_elsewhere(actor, session_id)
        if elsewhere is None:
            return edits
        return [
            e
            for e in edits
            if e["member_id"] != actor["id"]
            or e["session_id"] in (session_id, None)
            or e["session_id"] in elsewhere
            or e["tool"] == EXTERNAL_EDIT_TOOL
        ]

    def _claims_without_own_quiet(
        self, actor: MemberRecord, session_id: str | None, claims: list[ClaimRecord]
    ) -> list[ClaimRecord]:
        """*claims* less the automatic ones of the actor's own other sessions that need no word."""
        if not any(
            c["member_id"] == actor["id"] and c["source"] == "auto" and c["session_id"] not in (session_id, None)
            for c in claims
        ):
            return claims
        elsewhere = self._own_elsewhere(actor, session_id)
        if elsewhere is None:
            return claims
        return [
            c
            for c in claims
            if c["member_id"] != actor["id"]
            or c["source"] != "auto"
            or c["session_id"] in (session_id, None)
            or c["session_id"] in elsewhere
        ]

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
