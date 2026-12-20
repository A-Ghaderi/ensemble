"""Upgrading a database that has data in it."""

from __future__ import annotations

import sqlite3

from ensemble.server.storage.database import Database
from ensemble.server.storage.schema import MIGRATIONS


def _database_at(path: str, version: int) -> None:
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    for number, script in enumerate(MIGRATIONS[:version], start=1):
        conn.executescript(f"BEGIN;{script};PRAGMA user_version = {number};COMMIT;")
    conn.executescript(
        """
        INSERT INTO projects (id, name, join_code_hash, created_at) VALUES ('p', 'click', 'h', 1);
        INSERT INTO members (id, project_id, name, token_hash, created_at) VALUES ('m', 'p', 'sara', 't', 1);
        INSERT INTO sessions (id, project_id, member_id, external_id, agent, focus, started_at, last_seen)
            VALUES ('s', 'p', 'm', 'claude-1', 'claude-code', 'ETA', 1, 2);
        INSERT INTO intents (id, project_id, member_id, session_id, title, created_at, updated_at)
            VALUES ('i', 'p', 'm', 's', 'ETA', 1, 2);
        INSERT INTO edits (project_id, member_id, session_id, path, created_at) VALUES ('p', 'm', 's', 'a.py', 1);
        """
    )
    conn.close()


def test_v6_keeps_sessions_and_what_refers_to_them_and_accepts_new_agents(tmp_path):
    path = str(tmp_path / "old.db")
    _database_at(path, 5)
    db = Database(path)
    assert db.schema_version == len(MIGRATIONS)
    (session,) = db.all("SELECT id, external_id, agent, focus FROM sessions")
    assert session == {"id": "s", "external_id": "claude-1", "agent": "claude-code", "focus": "ETA"}
    assert db.all("SELECT session_id FROM intents") == [{"session_id": "s"}]
    db.execute(
        "INSERT INTO sessions (id, project_id, member_id, agent, started_at, last_seen) "
        "VALUES ('g', 'p', 'm', 'gemini', 3, 3)"
    )
    indexes = {r["name"] for r in db.all("SELECT name FROM sqlite_master WHERE tbl_name = 'sessions'")}
    assert {"ix_sessions_live", "ux_sessions_external"} <= indexes
    assert db.all("PRAGMA foreign_keys") == [{"foreign_keys": 1}]


def test_v9_keeps_reviewed_pull_requests(tmp_path):
    path = str(tmp_path / "old.db")
    _database_at(path, 8)
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute(
        "INSERT INTO github_pulls (project_id, repo, number, head_ref, head_sha, base_ref, state, updated_at) "
        "VALUES ('p', 'acme/shop', 7, 'x', 'h', 'main', 'open', 1)"
    )
    conn.close()
    db = Database(path)
    (pull,) = db.all("SELECT number, body, changes, signatures FROM github_pulls")
    assert pull == {"number": 7, "body": "", "changes": {}, "signatures": []}


def test_postgres_returns_the_id_of_every_table_the_database_numbers():
    """A table with ``INTEGER PRIMARY KEY AUTOINCREMENT`` must be in ``SERIAL_TABLES``, or Postgres inserts return 0."""
    import re

    from ensemble.server.storage.postgres import SERIAL_TABLES
    from ensemble.server.storage.schema import MIGRATIONS

    numbered = set(re.findall(r"CREATE TABLE (\w+) \(\s*id\s+INTEGER PRIMARY KEY AUTOINCREMENT", "\n".join(MIGRATIONS)))
    assert numbered == set(SERIAL_TABLES)
