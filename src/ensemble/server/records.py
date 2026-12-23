"""Typed shapes of stored rows and service results: the server's data contract.

These ``TypedDict``s are what repositories return, what services compose, and what FastAPI uses as
response models (so ``/api/docs`` documents the real payloads). They're declared with
``typing_extensions.TypedDict`` because pydantic requires it on Python < 3.12.
"""

from __future__ import annotations

from typing import Any, Literal

from typing_extensions import NotRequired, TypedDict

from ..domain import (
    Agent,
    ClaimMode,
    ClaimSource,
    Confidence,
    ConflictKind,
    Decision,
    DecisionStatus,
    EventType,
    FileChangeStatus,
    IntentStatus,
    MergeRiskKind,
    NotificationKind,
    Role,
    SessionStatus,
    Severity,
)
from .settings import SettingsDict

JSONObject = dict[str, Any]

# --------------------------------------------------------------------------- stored rows


class ProjectRecord(TypedDict):
    id: str
    name: str
    settings: SettingsDict
    created_at: float


class MemberRecord(TypedDict):
    id: str
    project_id: str
    name: str
    role: Role
    created_at: float


class SessionRecord(TypedDict):
    id: str
    project_id: str
    member_id: str
    member_name: str
    external_id: str | None
    agent: Agent
    cwd: str | None
    branch: str | None
    head: str | None
    focus: str | None
    status: SessionStatus
    started_at: float
    last_seen: float
    ended_at: float | None


class IntentRecord(TypedDict):
    id: str
    project_id: str
    member_id: str
    member_name: str
    session_id: str | None
    title: str
    description: str
    scope: list[str]
    symbols: list[str]
    status: IntentStatus
    handoff_note: str | None
    created_at: float
    updated_at: float
    implicit: bool
    """Inferred from the agent's prompt and edits: it declared nothing itself."""
    signatures: list[str]
    """Header lines of the definitions its session wrote (no bodies)."""


class ClaimRecord(TypedDict):
    id: str
    project_id: str
    member_id: str
    member_name: str
    session_id: str | None
    intent_id: str | None
    pattern: str
    symbol: str | None
    mode: ClaimMode
    source: ClaimSource
    reason: str | None
    created_at: float
    expires_at: float
    released_at: float | None


class EditRecord(TypedDict):
    id: int
    project_id: str
    member_id: str
    member_name: str
    session_id: str | None
    path: str
    symbols: list[str]
    tool: str | None
    lines_added: int
    lines_removed: int
    created_at: float


class NotificationRecord(TypedDict):
    id: int
    project_id: str
    member_id: str
    session_id: str | None
    kind: NotificationKind
    severity: Severity
    title: str
    body: str
    ref: JSONObject
    dedupe_key: str | None
    created_at: float
    delivered_at: float | None
    acked_at: float | None


class DecisionRecord(TypedDict):
    id: str
    project_id: str
    member_id: str
    member_name: str
    title: str
    body: str
    tags: list[str]
    status: DecisionStatus
    created_at: float


class EventRecord(TypedDict):
    id: int
    project_id: str
    type: EventType
    actor: str | None
    payload: JSONObject
    created_at: float


class FileChange(TypedDict):
    """How one file differs from the workspace's merge-base."""

    status: FileChangeStatus
    ranges: list[list[int]]
    """Changed base lines as half-open ``[start, end)`` intervals (1-based); ``start == end`` is an
    insertion before line ``start``."""
    symbols: list[str]
    """Functions/classes the change touches (coordinate-free, so comparable across base versions)."""
    tip_blob: NotRequired[str | None]
    """Blob id at the shared branch's tip, when the workspace's merge-base is behind it."""
    tip_ranges: NotRequired[list[list[int]]]
    """:attr:`ranges` translated onto that tip's line numbers."""
    blob: NotRequired[str | None]
    """Git blob id of the file's content in the workspace: two sides ending with the same content merge
    cleanly whatever their changes (e.g. the same new file created in both clones)."""
    base_blob: str | None
    """Git blob id of the file at the merge-base: equal blobs mean line numbers are comparable."""


class WorkspaceRecord(TypedDict):
    """One checkout's unmerged work, reported by ``ensemble daemon``."""

    id: str
    project_id: str
    member_id: str
    member_name: str
    key: str
    host: str
    root: str
    branch: str | None
    base_ref: str | None
    base_commit: str | None
    head: str | None
    files: dict[str, FileChange]
    updated_at: float


class MergeRisk(TypedDict):
    """A conflict expected when two workspaces' changes are both merged, seen from one of them."""

    path: str
    kind: MergeRiskKind
    confidence: Confidence
    severity: Severity
    member: str
    member_id: str
    workspace_id: str
    branch: str | None
    mine: list[list[int]]
    theirs: list[list[int]]
    symbols: list[str]
    message: str


class WorkingChange(TypedDict):
    """Someone else's unmerged change to the file being checked (input to the conflict engine)."""

    member_id: str
    member_name: str
    workspace_id: str
    branch: str | None
    status: FileChangeStatus
    symbols: list[str]
    ranges: list[list[int]]
    updated_at: float


class HotFile(TypedDict):
    path: str
    edits: int
    members: list[str]
    last_at: float


# --------------------------------------------------------------------------- conflict engine


class DependentActivity(TypedDict):
    """Someone's live work on a file that imports the file being checked."""

    path: str
    member_id: str
    member_name: str
    session_id: str | None
    kind: str
    at: float


class ConflictDict(TypedDict):
    kind: ConflictKind
    severity: Severity
    member: str
    message: str
    at: float
    session_id: NotRequired[str]
    intent_id: NotRequired[str]
    claim_id: NotRequired[str]
    pattern: NotRequired[str]
    symbol: NotRequired[str]
    path: NotRequired[str]


class CheckResultDict(TypedDict):
    path: str
    decision: Decision
    conflicts: list[ConflictDict]
    context: str
    ref: NotRequired[str]
    """The warning's reference for feedback (``w12``), when it warned or refused an edit attempt."""
    repeat_of: NotRequired[str]
    """Set when this session was already shown this very warning: the check then allows quietly."""


class IntentOverlap(TypedDict):
    """Why a declared/updated intent collides with someone else's intent or claim."""

    kind: ConflictKind
    severity: Severity
    member: str
    member_id: str
    session_id: str | None
    message: str
    intent_id: NotRequired[str]
    title: NotRequired[str]
    patterns: NotRequired[list[str]]
    claim_id: NotRequired[str]
    pattern: NotRequired[str]
    source: NotRequired[str]
    reason: NotRequired[str]
    """A semantic overlap's reason alone, without the declarer's point of view."""
    landed: NotRequired[bool]
    """The other work is already done: reuse it rather than write it again."""


class ClaimConflict(TypedDict):
    severity: Severity
    message: str
    pattern: NotRequired[str]
    claim_id: NotRequired[str]
    member: NotRequired[str]
    mode: NotRequired[ClaimMode]
    held_pattern: NotRequired[str]
    reason: NotRequired[str | None]
    refused: NotRequired[bool]


# --------------------------------------------------------------------------- service results


class CreateProjectResult(TypedDict):
    project: ProjectRecord
    join_code: str
    admin_member: NotRequired[MemberRecord]
    admin_token: NotRequired[str]


class JoinResult(TypedDict):
    member: MemberRecord
    token: str
    project: ProjectRecord


class MeResult(TypedDict):
    member: MemberRecord
    project: ProjectRecord


class DeclareIntentResult(TypedDict):
    intent: IntentRecord
    overlaps: list[IntentOverlap]
    claims: list[ClaimRecord]
    claim_conflicts: list[ClaimConflict]


class UpdateIntentResult(TypedDict):
    intent: IntentRecord
    overlaps: list[IntentOverlap]


class ClaimResult(TypedDict):
    claims: list[ClaimRecord]
    conflicts: list[ClaimConflict]


class ReleaseResult(TypedDict):
    released: int


class HandoffResult(TypedDict):
    notified: list[str]


class MessageResult(TypedDict):
    notifications: int


class DeliveredResult(TypedDict):
    delivered: int


class RemovedResult(TypedDict):
    removed: int


class AckResult(TypedDict):
    acked: int


class EditSummary(TypedDict):
    id: int
    path: str
    symbols: list[str]
    created_at: float


class RecordEditResult(TypedDict):
    edit: EditSummary
    notifications_created: int


class CheckBatchResult(TypedDict):
    results: dict[str, CheckResultDict]


class FileHistory(TypedDict):
    path: str
    claims: list[ClaimRecord]
    recent_edits: list[EditRecord]
    intents: list[IntentRecord]
    dependents: list[str]
    imports: list[str]


class TeamStatus(TypedDict):
    project: ProjectRecord
    members: list[MemberRecord]
    sessions: list[SessionRecord]
    intents: list[IntentRecord]
    claims: list[ClaimRecord]
    hot_files: list[HotFile]
    decisions: list[DecisionRecord]


class Briefing(TypedDict):
    text: str


class DigestMember(TypedDict):
    """What one person (and their agents) did in the digest's window."""

    name: str
    edits: int
    files: list[str]
    intents_done: list[str]
    intents_started: int
    messages: int


class DigestCollision(TypedDict):
    """Two people's work met: an edit warned or blocked, a predicted merge conflict, a handoff asked."""

    kind: Literal["blocked", "warned", "merge", "handoff"]
    actor: str | None
    path: str
    others: list[str]
    at: float


class Digest(TypedDict):
    since: float
    until: float
    members: list[DigestMember]
    collisions: list[DigestCollision]
    flagged: int
    truncated: bool


class JoinCode(TypedDict):
    join_code: str


class TokenResult(TypedDict):
    token: str


class RevokeResult(TypedDict):
    member: MemberRecord
    ended_sessions: int
    released_claims: int
    paused_intents: int


class WorkspaceReportResult(TypedDict):
    workspace: WorkspaceRecord
    risks: list[MergeRisk]
    notified: int


class FeedbackRecord(TypedDict):
    """What someone said about one warning."""

    ref: str
    kind: str
    useful: bool
    reason: str
    created_at: float


class KindFeedback(TypedDict):
    kind: str
    warnings: int
    rated: int
    not_useful: int
    acted: int
    """Shown warnings after which the agent reacted: messaged the teammate, asked for a handoff, or
    changed or dropped its intent (within :data:`~ensemble.server.services.feedback.ACT_WINDOW`)."""
    collided: int
    """Shown warnings followed by a predicted merge conflict on that file between the same people."""


class FeedbackReason(TypedDict):
    ref: str
    kind: str
    member: str
    reason: str
    at: float


class FeedbackSummary(TypedDict):
    """How often the team's warnings were judged useful, over the last *days*."""

    days: float
    warnings: int
    rated: int
    not_useful: int
    by_kind: list[KindFeedback]
    reasons: list[FeedbackReason]
    quiet: list[str]
    """Kinds whose low and medium warnings are stopped because the team rated them not useful."""
    shown: int
    """Warnings an agent was actually given (notifications count once delivered)."""
    acted: int
    collided: int


class MuteRecord(TypedDict):
    """Warnings a member asked not to get until ``ends_at``: those matching every field that is set."""

    id: int
    path: str
    about: str
    kind: str
    ends_at: float


class RatedWarning(TypedDict):
    """A warning someone received, with their rating (``None``: not rated)."""

    ref: str
    kind: str
    severity: str
    title: str
    at: float
    useful: bool | None


class Health(TypedDict):
    ok: bool
    version: str
    min_client: str
    build: str


class PullFinding(TypedDict):
    """Something a pull request's reviewers should know about another member's work."""

    path: str
    kind: str
    """``claim``, ``intent``, ``merge`` or ``semantic`` (the judge: duplicated or conflicting work)."""
    severity: Severity
    member: str
    message: str


class PullRecord(TypedDict):
    """A pull request of a linked GitHub repository, with Ensemble's latest verdict on it."""

    project_id: str
    repo: str
    number: int
    installation_id: int | None
    title: str
    author: str
    head_ref: str
    head_sha: str
    base_ref: str
    state: str
    check_run_id: int | None
    check_sha: str | None
    """The commit :attr:`check_run_id` reports on (a new push gets a new check run)."""
    comment_id: int | None
    conclusion: str | None
    findings: list[PullFinding]
    evaluated_event: int
    updated_at: float
    body: str
    changes: dict[str, FileChange]
    """What the pull request changes, as of its last review (compared with other open pull requests)."""
    signatures: list[str]
    """Headers of the definitions it adds or changes (for the semantic judge)."""


AlertChannel = Literal["slack", "discord"]


class AlertConfig(TypedDict):
    channel: AlertChannel
    url: str
    """Masked: enough to recognise it, not to use it."""
    min_severity: Severity
    created_at: float
