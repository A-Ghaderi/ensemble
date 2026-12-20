"""Database schema as forward-only migrations.

``MIGRATIONS[i]`` upgrades a database from ``user_version`` *i* to *i + 1*. Never edit a migration
that has shipped; append a new one. Allowed values in ``CHECK`` constraints come from
:mod:`ensemble.domain`, so the database and the code can't disagree about vocabulary.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

from ...domain import (
    AGENTS,
    CLAIM_MODES,
    DECISION_STATUSES,
    INTENT_STATUSES,
    SEVERITIES,
    ClaimSource,
    Role,
    SessionStatus,
)


def _one_of(column: str, values: Iterable[str]) -> str:
    allowed = ", ".join(f"'{v}'" for v in values)
    return f"CHECK ({column} IN ({allowed}))"


_ROLES: tuple[Role, ...] = ("admin", "member")
_SESSION_STATUSES: tuple[SessionStatus, ...] = ("active", "idle", "ended")
_CLAIM_SOURCES: tuple[ClaimSource, ...] = ("manual", "intent", "auto")
_V1_AGENTS = ("claude-code", "codex", "cursor", "mcp", "cli", "other")
"""The agents v1 knew: a shipped migration never changes."""

_V1 = f"""
CREATE TABLE projects (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    join_code_hash  TEXT NOT NULL,
    settings        TEXT NOT NULL DEFAULT '{{}}',
    created_at      REAL NOT NULL
);

CREATE TABLE members (
    id          TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL REFERENCES projects(id),
    name        TEXT NOT NULL,
    token_hash  TEXT NOT NULL UNIQUE,
    role        TEXT NOT NULL DEFAULT 'member' {_one_of("role", _ROLES)},
    created_at  REAL NOT NULL
);
CREATE UNIQUE INDEX ux_members_name ON members(project_id, name COLLATE NOCASE);

CREATE TABLE sessions (
    id           TEXT PRIMARY KEY,
    project_id   TEXT NOT NULL REFERENCES projects(id),
    member_id    TEXT NOT NULL REFERENCES members(id),
    external_id  TEXT,
    agent        TEXT NOT NULL {_one_of("agent", _V1_AGENTS)},
    cwd          TEXT,
    branch       TEXT,
    head         TEXT,
    focus        TEXT,
    status       TEXT NOT NULL DEFAULT 'active' {_one_of("status", _SESSION_STATUSES)},
    started_at   REAL NOT NULL,
    last_seen    REAL NOT NULL,
    ended_at     REAL
);
CREATE INDEX ix_sessions_live ON sessions(project_id, status, last_seen);
CREATE UNIQUE INDEX ux_sessions_external ON sessions(project_id, member_id, external_id)
    WHERE external_id IS NOT NULL;

CREATE TABLE intents (
    id            TEXT PRIMARY KEY,
    project_id    TEXT NOT NULL REFERENCES projects(id),
    member_id     TEXT NOT NULL REFERENCES members(id),
    session_id    TEXT REFERENCES sessions(id),
    title         TEXT NOT NULL,
    description   TEXT NOT NULL DEFAULT '',
    scope         TEXT NOT NULL DEFAULT '[]',
    symbols       TEXT NOT NULL DEFAULT '[]',
    status        TEXT NOT NULL DEFAULT 'active' {_one_of("status", INTENT_STATUSES)},
    handoff_note  TEXT,
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL
);
CREATE INDEX ix_intents_status ON intents(project_id, status, updated_at);
CREATE INDEX ix_intents_session ON intents(session_id);

CREATE TABLE claims (
    id           TEXT PRIMARY KEY,
    project_id   TEXT NOT NULL REFERENCES projects(id),
    member_id    TEXT NOT NULL REFERENCES members(id),
    session_id   TEXT REFERENCES sessions(id),
    intent_id    TEXT REFERENCES intents(id),
    pattern      TEXT NOT NULL,
    symbol       TEXT,
    mode         TEXT NOT NULL {_one_of("mode", CLAIM_MODES)},
    source       TEXT NOT NULL {_one_of("source", _CLAIM_SOURCES)},
    reason       TEXT,
    created_at   REAL NOT NULL,
    expires_at   REAL NOT NULL,
    released_at  REAL
);
CREATE INDEX ix_claims_live ON claims(project_id, released_at, expires_at);
CREATE INDEX ix_claims_session ON claims(session_id) WHERE released_at IS NULL;
CREATE INDEX ix_claims_intent ON claims(intent_id) WHERE released_at IS NULL;

CREATE TABLE edits (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id     TEXT NOT NULL REFERENCES projects(id),
    member_id      TEXT NOT NULL REFERENCES members(id),
    session_id     TEXT REFERENCES sessions(id),
    path           TEXT NOT NULL,
    symbols        TEXT NOT NULL DEFAULT '[]',
    tool           TEXT,
    lines_added    INTEGER NOT NULL DEFAULT 0,
    lines_removed  INTEGER NOT NULL DEFAULT 0,
    created_at     REAL NOT NULL
);
CREATE INDEX ix_edits_path ON edits(project_id, path, created_at);
CREATE INDEX ix_edits_time ON edits(project_id, created_at);

CREATE TABLE deps (
    project_id  TEXT NOT NULL REFERENCES projects(id),
    path        TEXT NOT NULL,
    imports     TEXT NOT NULL DEFAULT '[]',
    updated_at  REAL NOT NULL,
    PRIMARY KEY (project_id, path)
);

CREATE TABLE notifications (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id    TEXT NOT NULL REFERENCES projects(id),
    member_id     TEXT NOT NULL REFERENCES members(id),
    session_id    TEXT REFERENCES sessions(id),
    kind          TEXT NOT NULL,
    severity      TEXT NOT NULL DEFAULT 'info' {_one_of("severity", SEVERITIES)},
    title         TEXT NOT NULL,
    body          TEXT NOT NULL DEFAULT '',
    ref           TEXT NOT NULL DEFAULT '{{}}',
    dedupe_key    TEXT,
    created_at    REAL NOT NULL,
    delivered_at  REAL,
    acked_at      REAL
);
CREATE INDEX ix_notifications_pending ON notifications(project_id, member_id, acked_at, delivered_at);
CREATE INDEX ix_notifications_dedupe ON notifications(project_id, member_id, dedupe_key, created_at);
CREATE INDEX ix_notifications_session ON notifications(session_id) WHERE delivered_at IS NULL;

CREATE TABLE decisions (
    id          TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL REFERENCES projects(id),
    member_id   TEXT NOT NULL REFERENCES members(id),
    title       TEXT NOT NULL,
    body        TEXT NOT NULL DEFAULT '',
    tags        TEXT NOT NULL DEFAULT '[]',
    status      TEXT NOT NULL DEFAULT 'active' {_one_of("status", DECISION_STATUSES)},
    created_at  REAL NOT NULL
);
CREATE INDEX ix_decisions_project ON decisions(project_id, status, created_at);

CREATE TABLE events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id  TEXT NOT NULL REFERENCES projects(id),
    type        TEXT NOT NULL,
    actor       TEXT,
    payload     TEXT NOT NULL DEFAULT '{{}}',
    created_at  REAL NOT NULL
);
CREATE INDEX ix_events_project ON events(project_id, id);
"""

_V2 = """
CREATE TABLE workspaces (
    id           TEXT PRIMARY KEY,
    project_id   TEXT NOT NULL REFERENCES projects(id),
    member_id    TEXT NOT NULL REFERENCES members(id),
    key          TEXT NOT NULL,
    host         TEXT NOT NULL DEFAULT '',
    root         TEXT NOT NULL DEFAULT '',
    branch       TEXT,
    base_ref     TEXT,
    base_commit  TEXT,
    head         TEXT,
    files        TEXT NOT NULL DEFAULT '{}',
    updated_at   REAL NOT NULL
);
CREATE UNIQUE INDEX ux_workspaces_key ON workspaces(project_id, member_id, key);
CREATE INDEX ix_workspaces_recent ON workspaces(project_id, updated_at);
"""
"""v2: each checkout's unmerged changes (paths, line ranges, symbols) for merge-conflict prediction."""

_V3 = """
CREATE TABLE github_pulls (
    project_id       TEXT NOT NULL REFERENCES projects(id),
    repo             TEXT NOT NULL,
    number           INTEGER NOT NULL,
    installation_id  INTEGER,
    title            TEXT NOT NULL DEFAULT '',
    author           TEXT NOT NULL DEFAULT '',
    head_ref         TEXT NOT NULL,
    head_sha         TEXT NOT NULL,
    base_ref         TEXT NOT NULL,
    state            TEXT NOT NULL CHECK (state IN ('open', 'closed')),
    check_run_id     INTEGER,
    check_sha        TEXT,
    comment_id       INTEGER,
    conclusion       TEXT,
    findings         TEXT NOT NULL DEFAULT '[]',
    evaluated_event  INTEGER NOT NULL DEFAULT 0,
    updated_at       REAL NOT NULL,
    PRIMARY KEY (project_id, repo, number)
);
CREATE INDEX ix_github_pulls_open ON github_pulls(project_id, state);
"""

# v4: revoking a member keeps their row (name stays reserved, history stays attributed) but kills the token
_V4 = """
ALTER TABLE members ADD COLUMN revoked_at REAL;
"""

# v5: intents inferred from an agent's prompt and edits when it declared none, and the signatures
# (definition header lines, never bodies) of what each intent's session wrote
_V5 = """
ALTER TABLE intents ADD COLUMN implicit INTEGER NOT NULL DEFAULT 0;
ALTER TABLE intents ADD COLUMN signatures TEXT NOT NULL DEFAULT '[]';
"""

# v6: sessions from more agents (Gemini CLI, Aider). SQLite can't change a CHECK, so the table is rebuilt
# (migrations run with foreign keys off, then checked).
_V6 = f"""
CREATE TABLE sessions_v6 (
    id           TEXT PRIMARY KEY,
    project_id   TEXT NOT NULL REFERENCES projects(id),
    member_id    TEXT NOT NULL REFERENCES members(id),
    external_id  TEXT,
    agent        TEXT NOT NULL {_one_of("agent", AGENTS)},
    cwd          TEXT,
    branch       TEXT,
    head         TEXT,
    focus        TEXT,
    status       TEXT NOT NULL DEFAULT 'active' {_one_of("status", _SESSION_STATUSES)},
    started_at   REAL NOT NULL,
    last_seen    REAL NOT NULL,
    ended_at     REAL
);
INSERT INTO sessions_v6 (id, project_id, member_id, external_id, agent, cwd, branch, head, focus, status,
                         started_at, last_seen, ended_at)
    SELECT id, project_id, member_id, external_id, agent, cwd, branch, head, focus, status,
           started_at, last_seen, ended_at FROM sessions;
DROP TABLE sessions;
ALTER TABLE sessions_v6 RENAME TO sessions;
CREATE INDEX ix_sessions_live ON sessions(project_id, status, last_seen);
CREATE UNIQUE INDEX ux_sessions_external ON sessions(project_id, member_id, external_id)
    WHERE external_id IS NOT NULL;
"""

# v7: members who joined with their GitHub account (``ensemble login``), so the same account finds its
# member again on another machine
_V7 = """
CREATE TABLE github_identities (
    project_id  TEXT NOT NULL REFERENCES projects(id),
    github_id   INTEGER NOT NULL,
    login       TEXT NOT NULL,
    member_id   TEXT NOT NULL REFERENCES members(id),
    created_at  REAL NOT NULL,
    PRIMARY KEY (project_id, github_id)
);
"""

# v8: Slack / Discord channels that get the team's important alerts
_V8 = f"""
CREATE TABLE webhooks (
    project_id    TEXT NOT NULL REFERENCES projects(id),
    channel       TEXT NOT NULL CHECK (channel IN ('slack', 'discord')),
    url           TEXT NOT NULL,
    min_severity  TEXT NOT NULL DEFAULT 'high' {_one_of("min_severity", SEVERITIES)},
    created_at    REAL NOT NULL,
    PRIMARY KEY (project_id, channel)
);
"""

# v9: what a pull request says and changes, so open pull requests are compared with each other (merge
# conflicts) and, by the semantic judge, with everyone's work (duplicates)
_V9 = """
ALTER TABLE github_pulls ADD COLUMN body TEXT NOT NULL DEFAULT '';
ALTER TABLE github_pulls ADD COLUMN changes TEXT NOT NULL DEFAULT '{}';
ALTER TABLE github_pulls ADD COLUMN signatures TEXT NOT NULL DEFAULT '[]';
"""

# v10: the warnings agents were shown before an edit, and what people said about warnings (useful or
# not), so a team can see how often Ensemble is wrong
_V10 = """
CREATE TABLE warnings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id  TEXT NOT NULL REFERENCES projects(id),
    member_id   TEXT NOT NULL REFERENCES members(id),
    session_id  TEXT,
    path        TEXT NOT NULL,
    kind        TEXT NOT NULL,
    about       TEXT NOT NULL DEFAULT '',
    severity    TEXT NOT NULL,
    dedupe_key  TEXT NOT NULL,
    created_at  REAL NOT NULL
);
CREATE INDEX ix_warnings_recent ON warnings(project_id, created_at);
CREATE INDEX ix_warnings_dedupe ON warnings(project_id, dedupe_key, created_at);
CREATE TABLE feedback (
    project_id  TEXT NOT NULL REFERENCES projects(id),
    member_id   TEXT NOT NULL REFERENCES members(id),
    ref         TEXT NOT NULL,
    kind        TEXT NOT NULL,
    useful      INTEGER NOT NULL,
    reason      TEXT NOT NULL DEFAULT '',
    created_at  REAL NOT NULL,
    PRIMARY KEY (project_id, member_id, ref)
);
CREATE INDEX ix_feedback_recent ON feedback(project_id, created_at);
"""

_V11 = """
CREATE TABLE mutes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id  TEXT NOT NULL REFERENCES projects(id),
    member_id   TEXT NOT NULL REFERENCES members(id),
    path        TEXT NOT NULL DEFAULT '',
    about       TEXT NOT NULL DEFAULT '',
    kind        TEXT NOT NULL DEFAULT '',
    ends_at     REAL NOT NULL,
    created_at  REAL NOT NULL
);
CREATE INDEX ix_mutes_member ON mutes(project_id, member_id, ends_at);
"""

MIGRATIONS: Final[tuple[str, ...]] = (_V1, _V2, _V3, _V4, _V5, _V6, _V7, _V8, _V9, _V10, _V11)

JSON_COLUMNS: Final[frozenset[str]] = frozenset(
    {"settings", "scope", "symbols", "signatures", "imports", "ref", "tags", "payload", "files", "findings", "changes"}
)
"""Columns stored as JSON text and decoded transparently on read."""
