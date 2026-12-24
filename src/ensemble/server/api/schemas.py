"""Request bodies. Limits here are generous transport limits; services apply the domain limits."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from ... import untrusted
from ...domain import ClaimMode, DecisionStatus, FileChangeStatus, IntentClaimMode, IntentStatus, Policy

# Everything teammates write reaches other people's agents. Prose is redacted and cleaned on the way in
# (and quoted on the way out); identifiers lose characters that could break out of inline code.
Prose = Annotated[str, AfterValidator(untrusted.prose)]
Ident = Annotated[str, AfterValidator(untrusted.identifier)]


class Body(BaseModel):
    model_config = ConfigDict(extra="ignore")


class CreateProject(Body):
    name: str = Field(min_length=1, max_length=120)
    policy: Policy = "guarded"
    admin_name: str | None = None


class JoinProject(Body):
    project_id: str
    join_code: str
    name: str


class GitHubLogin(Body):
    project_id: str
    access_token: str = Field(min_length=1, max_length=500)
    name: str | None = Field(default=None, max_length=39)


class SettingsPatch(Body):
    policy: Policy | None = None
    recent_edit_minutes: float | None = None
    auto_claim_minutes: float | None = None
    intent_claim_hours: float | None = None
    session_idle_minutes: float | None = None
    session_expire_minutes: float | None = None
    notification_dedupe_minutes: float | None = None
    retention_days: float | None = None
    github_repo: str | None = Field(default=None, max_length=2000)
    github_allow: str | None = Field(default=None, max_length=2000)
    auto_quiet: bool | None = None


class AlertChannel(Body):
    url: str = Field(min_length=1, max_length=500)
    min_severity: str = "high"


class SessionStart(Body):
    external_id: str | None = Field(default=None, max_length=200)
    agent: str = "claude-code"
    cwd: Ident | None = Field(default=None, max_length=1000)
    branch: Ident | None = Field(default=None, max_length=300)
    head: str | None = Field(default=None, max_length=100)
    focus: Prose | None = Field(default=None, max_length=4000)


class SessionResolve(Body):
    cwd: Ident


class Heartbeat(Body):
    status: Literal["active", "idle"] | None = None
    focus: Prose | None = Field(default=None, max_length=4000)
    branch: Ident | None = Field(default=None, max_length=300)


class DeclareIntent(Body):
    session_id: str | None = None
    title: Prose = Field(min_length=1, max_length=500)
    description: Prose = Field(default="", max_length=20000)
    scope: list[Ident] = Field(default_factory=list, max_length=200)
    symbols: list[Ident] = Field(default_factory=list, max_length=200)
    claim_mode: IntentClaimMode = "none"


class IntentPatch(Body):
    session_id: str | None = None
    title: Prose | None = Field(default=None, max_length=500)
    description: Prose | None = Field(default=None, max_length=20000)
    scope: list[Ident] | None = Field(default=None, max_length=200)
    symbols: list[Ident] | None = Field(default=None, max_length=200)
    status: IntentStatus | None = None
    handoff_note: Prose | None = Field(default=None, max_length=20000)


class CreateClaim(Body):
    session_id: str | None = None
    intent_id: str | None = None
    patterns: list[Ident] = Field(min_length=1, max_length=50)
    symbol: Ident | None = Field(default=None, max_length=300)
    mode: ClaimMode = "soft"
    reason: Prose | None = Field(default=None, max_length=2000)
    ttl_minutes: float | None = Field(default=None, gt=0, le=7 * 24 * 60)


class ReleaseClaims(Body):
    claim_ids: list[str] | None = None
    patterns: list[Ident] | None = None
    session_id: str | None = None


class Check(Body):
    session_id: str | None = None
    path: Ident = Field(min_length=1, max_length=2000)
    symbols: list[Ident] = Field(default_factory=list, max_length=50)
    notify: bool = True
    """False for look-ahead checks that aren't an actual edit attempt."""


class CheckBatch(Body):
    session_id: str | None = None
    paths: list[Ident] = Field(max_length=500)


class InterfaceChange(Body):
    symbol: Ident = Field(min_length=1, max_length=200)
    kind: Literal["removed", "changed", "added"] | None = None
    """``None`` (older clients): ``removed`` when ``after`` is ``None``, else ``changed``."""
    before: Prose = Field(default="", max_length=400)
    after: Prose | None = Field(default=None, max_length=400)
    """``None``: the definition was removed or renamed."""


class RecordEdit(Body):
    session_id: str
    path: Ident = Field(min_length=1, max_length=2000)
    symbols: list[Ident] = Field(default_factory=list, max_length=50)
    tool: Ident | None = Field(default=None, max_length=50)
    lines_added: int = 0
    lines_removed: int = 0
    imports: list[Ident] | None = Field(default=None, max_length=500)
    signatures: list[Prose] = Field(default_factory=list, max_length=50)
    interface: list[InterfaceChange] = Field(default_factory=list, max_length=10)
    merging: bool = False
    """Made while resolving a merge conflict: recorded, but no teammate is told it changed their code."""
    age: float = Field(default=0.0, ge=0, le=24 * 3600)
    """Seconds since the edit was made, for one recorded later (a teammate's, mirrored by git sync)."""


class FileChangeBody(Body):
    status: FileChangeStatus = "modified"
    ranges: list[list[int]] = Field(default_factory=list, max_length=200)
    symbols: list[Ident] = Field(default_factory=list, max_length=50)
    base_blob: str | None = Field(default=None, max_length=64)
    blob: str | None = Field(default=None, max_length=64)
    tip_blob: str | None = Field(default=None, max_length=64)
    tip_ranges: list[list[int]] = Field(default_factory=list, max_length=200)


class WorkspaceReport(Body):
    host: Ident = Field(default="", max_length=200)
    root: Ident = Field(default="", max_length=1000)
    branch: Ident | None = Field(default=None, max_length=300)
    base_ref: Ident | None = Field(default=None, max_length=300)
    base_commit: str | None = Field(default=None, max_length=64)
    head: str | None = Field(default=None, max_length=64)
    files: dict[Ident, FileChangeBody] = Field(default_factory=dict, max_length=2000)


class SendMessage(Body):
    to: str = Field(min_length=1, max_length=100)
    body: Prose = Field(min_length=1, max_length=8000)
    session_id: str | None = None


class Delivered(Body):
    ids: list[int] = Field(max_length=500)


class Ack(Body):
    ids: list[int] = Field(max_length=500)


class Handoff(Body):
    path: Ident = Field(min_length=1, max_length=2000)
    message: Prose = Field(default="", max_length=4000)
    session_id: str | None = None


class RateWarning(Body):
    ref: str = Field(min_length=2, max_length=20)
    useful: bool
    reason: Prose = Field(default="", max_length=2000)


class Forget(Body):
    name: str = Field(default="", max_length=39)


class Mute(Body):
    path: Ident = Field(default="", max_length=500)
    member: str = Field(default="", max_length=39)
    kind: str = Field(default="", max_length=20)
    minutes: float = Field(default=240, ge=1, le=30 * 24 * 60)


class RecordDecision(Body):
    title: Prose = Field(min_length=1, max_length=500)
    body: Prose = Field(default="", max_length=20000)
    tags: list[Ident] = Field(default_factory=list, max_length=20)


class DecisionPatch(Body):
    status: DecisionStatus
