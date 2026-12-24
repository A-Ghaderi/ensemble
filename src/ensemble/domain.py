"""The shared vocabulary of Ensemble.

Every status, mode, kind and severity that crosses a module boundary (or the wire) is declared
here once, as a ``Literal`` type plus its tuple of allowed values. Literal types keep JSON payloads
and database columns plain strings while letting the type checker catch typos.
"""

from __future__ import annotations

from typing import Final, Literal, get_args

# --------------------------------------------------------------------------- conflicts

Severity = Literal["info", "low", "medium", "high", "block"]
"""How strongly a piece of overlapping work matters, in increasing order."""

SEVERITIES: Final[tuple[Severity, ...]] = get_args(Severity)
_SEVERITY_RANK: Final[dict[str, int]] = {s: i for i, s in enumerate(SEVERITIES)}


def severity_rank(severity: str) -> int:
    """Position of *severity* in :data:`SEVERITIES` (unknown values rank lowest)."""
    return _SEVERITY_RANK.get(severity, 0)


Decision = Literal["allow", "warn", "deny"]
"""Outcome of checking an edit: proceed silently, proceed with context, or stop."""

Policy = Literal["advisory", "guarded", "strict"]
"""How a project turns conflicts into decisions (see ``server.conflicts.decide``)."""
POLICIES: Final[tuple[Policy, ...]] = get_args(Policy)

ConflictKind = Literal["claim", "edit", "intent", "dependency", "semantic", "merge"]
"""``merge``: someone's unmerged work (in another checkout) changes the same code."""

# --------------------------------------------------------------------------- work items

ClaimMode = Literal["exclusive", "soft"]
CLAIM_MODES: Final[tuple[ClaimMode, ...]] = get_args(ClaimMode)

ClaimSource = Literal["manual", "intent", "auto"]
"""``auto`` claims are leases taken implicitly by editing a file."""

IntentClaimMode = Literal["none", "soft", "exclusive"]
INTENT_CLAIM_MODES: Final[tuple[IntentClaimMode, ...]] = get_args(IntentClaimMode)

IntentStatus = Literal["active", "blocked", "paused", "done", "abandoned"]
INTENT_STATUSES: Final[tuple[IntentStatus, ...]] = get_args(IntentStatus)
LIVE_INTENT_STATUSES: Final[tuple[IntentStatus, ...]] = ("active", "blocked")
OPEN_INTENT_STATUSES: Final[tuple[IntentStatus, ...]] = ("active", "blocked", "paused")
CLOSED_INTENT_STATUSES: Final[tuple[IntentStatus, ...]] = ("done", "abandoned")

DecisionStatus = Literal["active", "superseded"]
DECISION_STATUSES: Final[tuple[DecisionStatus, ...]] = get_args(DecisionStatus)

# --------------------------------------------------------------------------- workspaces (unmerged work)

FileChangeStatus = Literal["modified", "added", "deleted", "binary"]
"""How a file differs from the workspace's merge-base: ``binary`` changes can't be merged line by line."""
FILE_CHANGE_STATUSES: Final[tuple[FileChangeStatus, ...]] = get_args(FileChangeStatus)

MergeRiskKind = Literal["lines", "symbols", "file", "add_add", "delete_modify", "binary"]
"""Why two workspaces' changes to one file are expected to conflict when both are merged."""

Confidence = Literal["certain", "likely", "possible"]
"""``certain``: same base version and overlapping lines (git will conflict); ``likely``: same functions
changed from different base versions; ``possible``: same file changed, too little information."""

# --------------------------------------------------------------------------- people & sessions

Role = Literal["admin", "member"]

Agent = Literal["claude-code", "codex", "cursor", "gemini", "aider", "mcp", "cli", "other"]
AGENTS: Final[tuple[Agent, ...]] = get_args(Agent)
HOOKED_AGENT: Final[Agent] = "claude-code"
HOOKED_AGENTS: Final[tuple[Agent, ...]] = ("claude-code", "codex", "gemini", "cursor")
"""Agents whose sessions hooks register: an MCP process in the same folder attaches to the latest one
(measured with Codex, 2026-12-24: matching Claude Code only gave each Codex session a second, "mcp" one)."""
EXTERNAL_EDIT_TOOL: Final = "editor"
"""``tool`` of edits the daemon's watcher noticed outside any hooked agent (an editor, a script)."""
WORKSPACE_SESSION_PREFIX: Final = "workspace:"
"""``external_id`` prefix of the session a daemon records editor edits on: no agent reads its inbox."""
"""The agent whose sessions are registered by hooks (and which MCP processes attach to)."""

SessionStatus = Literal["active", "idle", "ended"]

# --------------------------------------------------------------------------- notifications & events

NotificationKind = Literal[
    "message",
    "edit_impact",
    "intent_overlap",
    "claim_overlap",
    "blocked_attempt",
    "handoff_request",
    "handoff",
    "decision",
    "claim_released",
    "merge_risk",
]

EventType = Literal[
    "github.pull_reviewed",
    "project.created",
    "project.settings",
    "member.joined",
    "session.started",
    "session.resumed",
    "session.focus",
    "session.status",
    "session.ended",
    "session.expired",
    "intent.declared",
    "intent.updated",
    "intent.completed",
    "intent.abandoned",
    "claim.created",
    "claim.released",
    "edit",
    "conflict.warned",
    "conflict.blocked",
    "handoff.requested",
    "message",
    "decision.recorded",
    "decision.updated",
    "merge.predicted",
    "safety.flagged",
    "member.revoked",
    "member.token_rotated",
    "warning.rated",
]
EVENT_TYPES: Final[tuple[EventType, ...]] = get_args(EventType)

BROADCAST_RECIPIENT: Final = "all"
"""Message recipient meaning "every other member"."""
