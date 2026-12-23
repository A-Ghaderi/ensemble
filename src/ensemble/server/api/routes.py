"""HTTP routes: thin adapters from request bodies to service calls.

Return annotations are the response models, so ``/api/docs`` documents the real payloads.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request

from ... import __version__, compat
from ..errors import NotFound, PermissionDenied
from ..records import (
    AckResult,
    AlertConfig,
    Briefing,
    CheckBatchResult,
    CheckResultDict,
    ClaimRecord,
    ClaimResult,
    CreateProjectResult,
    DecisionRecord,
    DeclareIntentResult,
    DeliveredResult,
    Digest,
    EventRecord,
    FeedbackRecord,
    FeedbackSummary,
    FileHistory,
    HandoffResult,
    Health,
    IntentRecord,
    JoinCode,
    JoinResult,
    MeResult,
    MergeRisk,
    MessageResult,
    MuteRecord,
    NotificationRecord,
    ProjectRecord,
    RatedWarning,
    RecordEditResult,
    ReleaseResult,
    RemovedResult,
    RevokeResult,
    SessionRecord,
    TeamStatus,
    TokenResult,
    UpdateIntentResult,
    WorkspaceRecord,
    WorkspaceReportResult,
)
from . import schemas
from .deps import EnsembleDep, MemberDep, limiter, require_admin
from .limits import JOIN_FAILURES, MESSAGE_RATE

public = APIRouter(prefix="/api/v1")
admin = APIRouter(prefix="/api/v1/admin", dependencies=[Depends(require_admin)], tags=["admin"])
project = APIRouter(prefix="/api/v1/p/{pid}")
BUILD = compat.build()
"""The install this server started from (``ensemble up`` restarts a local server after an update)."""

# --------------------------------------------------------------------------- public & admin


@public.get("/health")
def health() -> Health:
    return {"ok": True, "version": __version__, "min_client": compat.MIN_CLIENT, "build": BUILD}


@public.post("/join")
def join(body: schemas.JoinProject, request: Request, ensemble: EnsembleDep) -> JoinResult:
    # wrong codes are counted per project: guessing a code (48 bits) is slow even unlimited; this makes it hopeless
    limiter(request).check(f"join:{body.project_id}", JOIN_FAILURES, "failed joins")
    try:
        return ensemble.projects.join(body.project_id, body.join_code, body.name)
    except PermissionDenied:
        limiter(request).take(f"join:{body.project_id}", JOIN_FAILURES, "failed joins")
        raise


@public.get("/auth/github")
def github_auth(ensemble: EnsembleDep) -> dict[str, str]:
    """What ``ensemble login`` needs for GitHub's device flow (404: this server has no GitHub login)."""
    users = ensemble.projects.github_users
    if users is None:
        raise NotFound("this server has no GitHub login (ENSEMBLE_GITHUB_CLIENT_ID is not set)")
    return {"client_id": users.client_id, "web_url": users.web_url}


@public.post("/login/github")
def github_login(body: schemas.GitHubLogin, ensemble: EnsembleDep) -> JoinResult:
    """Join, or come back on another machine, with a GitHub user token (used once, never stored)."""
    return ensemble.projects.github_join(body.project_id, body.access_token, body.name)


@admin.post("/projects")
def create_project(body: schemas.CreateProject, ensemble: EnsembleDep) -> CreateProjectResult:
    return ensemble.projects.create(body.name, body.policy, body.admin_name)


@admin.post("/projects/{pid}/join-code")
def rotate_join_code(pid: str, ensemble: EnsembleDep) -> JoinCode:
    return {"join_code": ensemble.projects.rotate_join_code(pid)}


# --------------------------------------------------------------------------- project & sessions


@project.get("/me")
def me(pid: str, member: MemberDep, ensemble: EnsembleDep) -> MeResult:
    return {"member": member, "project": ensemble.projects.get(pid)}


@project.post("/me/token")
def rotate_token(member: MemberDep, ensemble: EnsembleDep) -> TokenResult:
    """Replace the caller's token (the current one stops working immediately)."""
    return {"token": ensemble.projects.rotate_token(member)}


@project.post("/join-code")
def rotate_project_join_code(member: MemberDep, ensemble: EnsembleDep) -> JoinCode:
    """Admins: invalidate the join code (e.g. after revoking someone who knew it)."""
    return {"join_code": ensemble.projects.rotate_join_code_as(member)}


@project.post("/members/{name}/revoke")
def revoke_member(name: str, member: MemberDep, ensemble: EnsembleDep) -> RevokeResult:
    """Admins: lock a member out now (lost laptop, leaked token, left the team)."""
    return ensemble.projects.revoke(member, name)


@project.get("/status")
def status(pid: str, member: MemberDep, ensemble: EnsembleDep) -> TeamStatus:
    return ensemble.views.status(pid)


@project.patch("/settings")
def update_settings(body: schemas.SettingsPatch, member: MemberDep, ensemble: EnsembleDep) -> ProjectRecord:
    return ensemble.projects.update_settings(member, body.model_dump(exclude_none=True))


@project.get("/alerts")
def list_alerts(member: MemberDep, ensemble: EnsembleDep) -> list[AlertConfig]:
    return ensemble.alerts.list(member)


@project.put("/alerts/{channel}")
def set_alert(channel: str, body: schemas.AlertChannel, member: MemberDep, ensemble: EnsembleDep) -> AlertConfig:
    return ensemble.alerts.configure(member, channel, body.url, body.min_severity)


@project.delete("/alerts/{channel}")
def remove_alert(channel: str, member: MemberDep, ensemble: EnsembleDep) -> dict[str, bool]:
    return {"removed": ensemble.alerts.remove(member, channel)}


@project.post("/alerts/{channel}/test")
def test_alert(channel: str, member: MemberDep, ensemble: EnsembleDep) -> dict[str, bool]:
    ensemble.alerts.test(member, channel)
    return {"sent": True}


@project.post("/sessions")
def upsert_session(body: schemas.SessionStart, member: MemberDep, ensemble: EnsembleDep) -> SessionRecord:
    session = ensemble.sessions.upsert(member, **body.model_dump())
    if session["focus"]:
        ensemble.intents.track_focus(member, session)
    return session


@project.post("/sessions/resolve")
def resolve_session(body: schemas.SessionResolve, member: MemberDep, ensemble: EnsembleDep) -> SessionRecord:
    return ensemble.sessions.resolve(member, body.cwd)


@project.post("/sessions/{sid}/heartbeat")
def heartbeat(sid: str, body: schemas.Heartbeat, member: MemberDep, ensemble: EnsembleDep) -> SessionRecord:
    session = ensemble.sessions.heartbeat(member, sid, **body.model_dump())
    if body.focus:
        ensemble.intents.track_focus(member, session)
    return session


@project.post("/sessions/{sid}/end")
def end_session(sid: str, member: MemberDep, ensemble: EnsembleDep) -> SessionRecord:
    return ensemble.sessions.end(member, sid)


# --------------------------------------------------------------------------- intents & claims


@project.post("/intents")
def declare_intent(body: schemas.DeclareIntent, member: MemberDep, ensemble: EnsembleDep) -> DeclareIntentResult:
    return ensemble.intents.declare(member, **body.model_dump())


@project.patch("/intents/{iid}")
def update_intent(iid: str, body: schemas.IntentPatch, member: MemberDep, ensemble: EnsembleDep) -> UpdateIntentResult:
    return ensemble.intents.update(member, iid, **body.model_dump(exclude_none=True))


@project.get("/intents")
def list_intents(pid: str, member: MemberDep, ensemble: EnsembleDep, status: str | None = None) -> list[IntentRecord]:
    return ensemble.intents.by_status(pid, status)


@project.post("/claims")
def create_claim(body: schemas.CreateClaim, member: MemberDep, ensemble: EnsembleDep) -> ClaimResult:
    return ensemble.claims.create(member, **body.model_dump())


@project.post("/claims/release")
def release_claims(body: schemas.ReleaseClaims, member: MemberDep, ensemble: EnsembleDep) -> ReleaseResult:
    return ensemble.claims.release(member, **body.model_dump())


@project.get("/claims")
def list_claims(pid: str, member: MemberDep, ensemble: EnsembleDep) -> list[ClaimRecord]:
    return ensemble.claims.active(pid)


@project.post("/handoff")
def request_handoff(body: schemas.Handoff, member: MemberDep, ensemble: EnsembleDep) -> HandoffResult:
    return ensemble.claims.request_handoff(member, body.path, body.message, body.session_id)


# --------------------------------------------------------------------------- activity


@project.post("/check")
def check(body: schemas.Check, member: MemberDep, ensemble: EnsembleDep) -> CheckResultDict:
    return ensemble.activity.check(member, body.path, body.symbols, body.session_id, notify=body.notify)


@project.post("/check/batch")
def check_batch(body: schemas.CheckBatch, member: MemberDep, ensemble: EnsembleDep) -> CheckBatchResult:
    return ensemble.activity.check_batch(member, body.paths, body.session_id)


@project.post("/edits")
def record_edit(body: schemas.RecordEdit, member: MemberDep, ensemble: EnsembleDep) -> RecordEditResult:
    return ensemble.activity.record_edit(member, **body.model_dump())


@project.get("/files")
def file_history(pid: str, path: str, member: MemberDep, ensemble: EnsembleDep) -> FileHistory:
    return ensemble.activity.file_history(pid, path)


@project.put("/workspaces/{key}")
def report_workspace(
    key: str, body: schemas.WorkspaceReport, member: MemberDep, ensemble: EnsembleDep
) -> WorkspaceReportResult:
    """Replace one checkout's unmerged changes (sent by `ensemble daemon`); returns predicted conflicts."""
    report = body.model_dump()
    files = report.pop("files")
    return ensemble.workspaces.report(member, key, files=files, **report)


@project.delete("/workspaces/{key}")
def remove_workspace(key: str, member: MemberDep, ensemble: EnsembleDep) -> RemovedResult:
    return {"removed": ensemble.workspaces.remove(member, key)}


@project.get("/workspaces")
def list_workspaces(pid: str, member: MemberDep, ensemble: EnsembleDep) -> list[WorkspaceRecord]:
    return ensemble.workspaces.recent(pid)


@project.get("/merge-risks")
def merge_risks(member: MemberDep, ensemble: EnsembleDep) -> list[MergeRisk]:
    """Conflicts predicted between the caller's checkouts and everyone else's unmerged work."""
    return ensemble.workspaces.risks(member)


# --------------------------------------------------------------------------- communication


@project.post("/messages")
def send_message(
    body: schemas.SendMessage, request: Request, member: MemberDep, ensemble: EnsembleDep
) -> MessageResult:
    # a stricter budget than other requests: each message lands in someone's agent context, `all` in everyone's
    cost = 3.0 if body.to.strip().lower() in ("all", "@all", "*") else 1.0
    limiter(request).take(f"messages:{member['id']}", MESSAGE_RATE, "messages", cost)
    return ensemble.notifications.send_message(member, body.to, body.body, body.session_id)


@project.get("/notifications")
def notifications(
    member: MemberDep,
    ensemble: EnsembleDep,
    session_id: str | None = None,
    mark_delivered: bool = False,
    include_delivered: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[NotificationRecord]:
    return ensemble.notifications.pending(
        member, session_id, mark_delivered=mark_delivered, include_delivered=include_delivered, limit=limit
    )


@project.post("/notifications/delivered")
def mark_delivered(body: schemas.Delivered, member: MemberDep, ensemble: EnsembleDep) -> DeliveredResult:
    """Record that these notifications were shown to the member's agent."""
    return {"delivered": ensemble.notifications.mark_delivered(member, body.ids)}


@project.post("/notifications/ack")
def ack(body: schemas.Ack, member: MemberDep, ensemble: EnsembleDep) -> AckResult:
    return ensemble.notifications.ack(member, body.ids)


@project.post("/decisions")
def record_decision(body: schemas.RecordDecision, member: MemberDep, ensemble: EnsembleDep) -> DecisionRecord:
    return ensemble.decisions.record(member, body.title, body.body, body.tags)


@project.get("/decisions")
def list_decisions(
    pid: str, member: MemberDep, ensemble: EnsembleDep, q: str | None = None, include_superseded: bool = False
) -> list[DecisionRecord]:
    return ensemble.decisions.search(pid, q, include_superseded=include_superseded)


@project.patch("/decisions/{did}")
def update_decision(did: str, body: schemas.DecisionPatch, member: MemberDep, ensemble: EnsembleDep) -> DecisionRecord:
    return ensemble.decisions.update(member, did, body.status)


@project.post("/feedback")
def rate_warning(body: schemas.RateWarning, member: MemberDep, ensemble: EnsembleDep) -> FeedbackRecord:
    """Say whether a warning (``w12``: before an edit, ``n34``: a notification) was useful."""
    return ensemble.feedback.rate(member, body.ref, body.useful, body.reason)


@project.get("/feedback")
def feedback_summary(
    pid: str, member: MemberDep, ensemble: EnsembleDep, days: Annotated[float, Query(ge=1, le=365)] = 30
) -> FeedbackSummary:
    """How many warnings the team got, and how many were judged not useful."""
    return ensemble.feedback.summary(pid, days)


@project.get("/feedback/mine")
def my_warnings(
    member: MemberDep, ensemble: EnsembleDep, days: Annotated[float, Query(ge=1, le=90)] = 7
) -> list[RatedWarning]:
    """The caller's recent warnings, with their references and how they rated them."""
    return ensemble.feedback.recent(member, days)


@project.get("/export")
def export(
    member: MemberDep, ensemble: EnsembleDep, everything: Annotated[bool, Query(alias="all")] = False
) -> dict[str, Any]:
    """Everything stored about the caller (``all``: the whole project, admins)."""
    return ensemble.privacy.export(member, everything=everything)


@project.post("/forget")
def forget(body: schemas.Forget, member: MemberDep, ensemble: EnsembleDep) -> dict[str, Any]:
    """Remove the caller's data (or, admins, a named member's) and retire the name."""
    return ensemble.privacy.forget(member, body.name or None)


@project.post("/mutes")
def mute(body: schemas.Mute, member: MemberDep, ensemble: EnsembleDep) -> MuteRecord:
    """Stop the caller's warnings about a path, a teammate or a kind (all that are given) for a while."""
    return ensemble.noise.mute(member, path=body.path, member=body.member, kind=body.kind, minutes=body.minutes)


@project.get("/mutes")
def mutes(member: MemberDep, ensemble: EnsembleDep) -> list[MuteRecord]:
    return ensemble.noise.mutes(member)


@project.delete("/mutes")
def unmute_all(member: MemberDep, ensemble: EnsembleDep) -> RemovedResult:
    return {"removed": ensemble.noise.unmute(member)}


@project.delete("/mutes/{mute_id}")
def unmute(mute_id: int, member: MemberDep, ensemble: EnsembleDep) -> RemovedResult:
    return {"removed": ensemble.noise.unmute(member, mute_id)}


# --------------------------------------------------------------------------- read models


@project.get("/briefing")
def briefing(member: MemberDep, ensemble: EnsembleDep, session_id: str | None = None) -> Briefing:
    return {"text": ensemble.views.briefing(member, session_id)}


@project.get("/digest")
def digest(
    pid: str, member: MemberDep, ensemble: EnsembleDep, hours: Annotated[float, Query(gt=0, le=24 * 31)] = 24.0
) -> Digest:
    """What each person's agents did in the last *hours*, and where their work met."""
    return ensemble.views.digest(pid, ensemble.views.ctx.now() - hours * 3600)


@project.get("/events")
def events(
    pid: str, member: MemberDep, ensemble: EnsembleDep, after: int = 0, limit: Annotated[int, Query(ge=1, le=500)] = 100
) -> list[EventRecord]:
    return ensemble.views.events(pid, after, limit)
