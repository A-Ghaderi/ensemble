"""A database at every schema version, with a row in every table, upgrades to the current one: nothing is
lost, the server reads all of it, and the team carries on working."""

from __future__ import annotations

import os
import re
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ensemble.server.app import create_app
from ensemble.server.storage.database import Database
from ensemble.server.storage.schema import MIGRATIONS
from ensemble.server.tokens import hash_secret

ADMIN = "tok_admin_0123456789abcdef"
MEMBER = "tok_member_0123456789abcdef"
NOW = time.time()

JSON_LISTS = {"scope", "symbols", "signatures", "changes", "paths", "imports", "refs", "files"}
JSON_OBJECTS = {"settings", "payload", "data", "details", "meta", "report", "body_json"}
"""Columns holding JSON, by name: a filler string there would be a row no real server ever wrote."""
VALUES = {
    ("notifications", "kind"): "edit_impact",
    ("events", "type"): "edit",
    ("warnings", "kind"): "edit",
    ("mutes", "kind"): "edit",
    ("feedback", "kind"): "edit",
    ("webhooks", "url"): "https://hooks.slack.com/services/T0/B0/x",
}
"""Columns the server reads as one of a few values (checked by its types, not the database)."""


def _at_version(path: Path, version: int) -> sqlite3.Connection:
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    for number, script in enumerate(MIGRATIONS[:version], start=1):
        conn.executescript(f"BEGIN;{script};PRAGMA user_version = {number};COMMIT;")
    return conn


def _tables(conn: sqlite3.Connection) -> list[str]:
    """Every table, each after the tables it refers to."""
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
    pending = {r[0]: {f[2] for f in conn.execute(f"PRAGMA foreign_key_list({r[0]})")} - {r[0]} for r in rows}
    ordered: list[str] = []
    while pending:
        ready = sorted(t for t, needs in pending.items() if needs <= set(ordered))
        assert ready, f"foreign keys go round in circles: {pending}"
        ordered += ready
        for t in ready:
            del pending[t]
    return ordered


def _allowed(conn: sqlite3.Connection, table: str) -> dict[str, list[str]]:
    """The values each CHECK (col IN (...)) allows."""
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = ?", (table,)).fetchone()[0]
    return {col: re.findall(r"'([^']+)'", values) for col, values in re.findall(r"CHECK \((\w+) IN \(([^)]*)\)", sql)}


def _fill(conn: sqlite3.Connection, table: str, seeded: dict[str, list[object]], n: int) -> None:
    """Insert *n* rows into *table*: every column that has no default, foreign keys pointing at seeded rows."""
    columns = conn.execute(f"PRAGMA table_info({table})").fetchall()  # cid, name, type, notnull, default, pk
    fks = {row[3]: (row[2], row[4]) for row in conn.execute(f"PRAGMA foreign_key_list({table})")}
    allowed = _allowed(conn, table)
    for i in range(n):
        values: dict[str, object] = {}
        for _, name, declared, notnull, default, pk in columns:
            kind = (declared or "").upper()
            if pk and "INT" in kind and sum(1 for c in columns if c[5]) == 1:
                continue  # rowid
            if name in fks:
                target_table, _ = fks[name]
                pool = seeded[target_table]
                values[name] = pool[0] if target_table == "projects" else pool[i % len(pool)]  # one team
            elif table == "members" and name == "token_hash":
                values[name] = hash_secret([ADMIN, MEMBER][i % 2])
            elif table == "members" and name == "role":
                values[name] = ["admin", "member"][i % 2]
            elif table == "members" and name == "name":
                values[name] = ["sara", "omar"][i % 2]
            elif (table, name) in VALUES:
                values[name] = VALUES[table, name]
            elif name in allowed:
                values[name] = allowed[name][i % len(allowed[name])]
            elif default is not None or (not notnull and not pk):
                continue
            elif name in JSON_LISTS:
                values[name] = "[]"
            elif name in JSON_OBJECTS:
                values[name] = "{}"
            elif name.endswith("_at") or name in ("last_seen", "expires", "until") or "REAL" in kind:
                values[name] = NOW - 60 + i
            elif "INT" in kind:
                values[name] = i + 1
            else:
                values[name] = f"{table[:4]}{i}-{name}" if not pk else f"{table[:3]}_{i}_{name}"
        cols = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        cursor = conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", list(values.values()))  # noqa: S608
        pk_cols = [c[1] for c in columns if c[5]]
        seeded.setdefault(table, []).append(
            values.get(pk_cols[0]) if pk_cols and pk_cols[0] in values else cursor.lastrowid
        )


def _counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in _tables(conn)}  # noqa: S608


@pytest.mark.parametrize("version", range(1, len(MIGRATIONS)))
def test_a_database_at_every_version_upgrades_whole_and_keeps_working(tmp_path, version):
    path = tmp_path / "ensemble.db"
    conn = _at_version(path, version)
    seeded: dict[str, list[object]] = {}
    for table in _tables(conn):
        _fill(conn, table, seeded, n=2)
    before = _counts(conn)
    project = seeded["projects"][0]
    conn.close()

    Database(str(path)).close()  # the upgrade, as `ensemble serve` runs it on start
    after = _counts(sqlite3.connect(path))
    assert sqlite3.connect(path).execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
    for table, count in before.items():
        assert after[table] == count, f"v{version}: {table} had {count} rows, has {after[table]}"
    assert sqlite3.connect(path).execute("PRAGMA foreign_key_check").fetchall() == []

    api = TestClient(create_app(db_path=str(path), admin_token="adm"))
    base = f"/api/v1/p/{project}"
    admin = {"Authorization": f"Bearer {ADMIN}"}
    member = {"Authorization": f"Bearer {MEMBER}"}
    # the server reads every row it kept: an export of the whole project touches each table
    exported = api.get(f"{base}/export", params={"all": "true"}, headers=admin)
    assert exported.status_code == 200, exported.text
    for path_ in ("/status", "/briefing", "/notifications", "/intents"):
        answer = api.get(base + path_, headers=member)
        assert answer.status_code == 200, f"v{version} GET {path_}: {answer.text}"
    # and the team carries on: a new session, an edit, a teammate warned
    session = api.post(f"{base}/sessions", json={"agent": "claude-code", "external_id": "new"}, headers=member)
    assert session.status_code == 200, session.text
    edit = api.post(f"{base}/edits", json={"session_id": session.json()["id"], "path": "src/app.py"}, headers=member)
    assert edit.status_code == 200, edit.text


FIRST_POSTGRES_VERSION = 9
"""Postgres support came with schema v9: no Postgres database is older."""


@pytest.mark.skipif(os.environ.get("ENSEMBLE_TEST_POSTGRES") != "1", reason="set ENSEMBLE_TEST_POSTGRES=1")
@pytest.mark.parametrize("version", range(FIRST_POSTGRES_VERSION, len(MIGRATIONS)))
def test_a_postgres_database_upgraded_step_by_step_matches_a_new_one(postgres_server, version):
    from ensemble.server.storage.postgres import POSTGRES_MIGRATIONS, PostgresDatabase, _translated

    def columns(name: str) -> dict[str, list[tuple[str, str, str]]]:
        db = PostgresDatabase(postgres_server.get_uri(name))
        try:
            rows = db.all(
                "SELECT table_name, column_name, data_type, is_nullable FROM information_schema.columns "
                "WHERE table_schema = 'public' ORDER BY table_name, column_name"
            )
        finally:
            db.close()
        found: dict[str, list[tuple[str, str, str]]] = {}
        for r in rows:
            found.setdefault(r["table_name"], []).append((r["column_name"], r["data_type"], r["is_nullable"]))
        return found

    old, new = f"up{version}", f"fresh{version}"
    postgres_server.psql(f"CREATE DATABASE {old};")
    postgres_server.psql(f"CREATE DATABASE {new};")
    try:
        import psycopg

        with psycopg.connect(postgres_server.get_uri(old), autocommit=True) as conn:
            for number in range(1, version + 1):
                conn.execute(POSTGRES_MIGRATIONS.get(number) or _translated(MIGRATIONS[number - 1]))
            conn.execute("CREATE TABLE ensemble_schema (version BIGINT NOT NULL)")
            conn.execute("INSERT INTO ensemble_schema (version) VALUES (%s)", (version,))
        upgraded = columns(old)  # opening it upgrades it
        assert len(upgraded) >= 15, upgraded
        assert upgraded == columns(new)
    finally:
        postgres_server.psql(f"DROP DATABASE {old};")
        postgres_server.psql(f"DROP DATABASE {new};")
