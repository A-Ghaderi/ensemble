"""PostgreSQL storage. The whole service suite also runs on it: ENSEMBLE_TEST_POSTGRES=1 pytest tests/server."""

from __future__ import annotations

import os
import re
import sqlite3

import pytest

from ensemble.server.storage import Database
from ensemble.server.storage.postgres import describe, is_postgres, postgres_schema, translate
from ensemble.server.storage.schema import MIGRATIONS


def test_queries_are_translated_for_postgres():
    assert translate("SELECT * FROM t WHERE a = ? AND b LIKE ?") == "SELECT * FROM t WHERE a = %s AND b ILIKE %s"
    assert translate("SELECT GROUP_CONCAT(DISTINCT m.name) AS x") == "SELECT string_agg(DISTINCT m.name, ',') AS x"
    assert (
        translate("EXISTS (SELECT 1 FROM json_each(d.imports) j WHERE j.value = ?)")
        == "EXISTS (SELECT 1 FROM json_array_elements_text(d.imports::json) AS j(value) WHERE j.value = %s)"
    )
    assert translate("WHERE name = ? COLLATE NOCASE") == "WHERE lower(name) = lower(%s)"
    assert translate("SELECT '100%'") == "SELECT '100%%'"


def test_the_postgres_schema_is_the_sqlite_schema():
    ddl = postgres_schema()
    assert "AUTOINCREMENT" not in ddl
    assert "COLLATE" not in ddl
    assert " REAL" not in ddl
    assert "CREATE UNIQUE INDEX ux_members_name ON members(project_id, lower(name))" in ddl
    assert ddl.index("CREATE TABLE projects") < ddl.index("CREATE TABLE members") < ddl.index("CREATE TABLE claims")
    conn = sqlite3.connect(":memory:")
    for script in MIGRATIONS:
        conn.executescript(script)
    tables = [
        r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
    ]
    for table in tables:
        columns = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
        block = ddl[ddl.index(f"CREATE TABLE {table} (") :].split(");", 1)[0]
        for column in columns:
            assert re.search(rf"[(,\n]\s*{column} ", block), (table, column)


def test_targets_and_passwords():
    assert is_postgres("postgresql://u:p@h/db")
    assert is_postgres("pgserver:/data")
    assert not is_postgres("ensemble.db")
    assert describe("postgresql://ensemble:s3cret@db.internal:5432/ensemble") == (
        "postgresql://ensemble:***@db.internal:5432/ensemble"
    )
    assert describe("pgserver:/var/lib/ensemble") == "pgserver:/var/lib/ensemble"


@pytest.mark.skipif(os.environ.get("ENSEMBLE_TEST_POSTGRES") != "1", reason="set ENSEMBLE_TEST_POSTGRES=1")
def test_the_suite_really_runs_on_postgres(db, team):
    from ensemble.server.storage.postgres import PostgresDatabase

    assert isinstance(db, PostgresDatabase)
    assert db.schema_version == len(MIGRATIONS)
    assert db.scalar("SELECT COUNT(*) FROM events") >= 1
    with pytest.raises(Exception, match="duplicate key"):  # the case-insensitive unique name, as in SQLite
        db.insert("members", {"id": "x", "project_id": team.pid, "name": "SARA", "token_hash": "h",
                              "created_at": 0.0})  # fmt: skip


def test_sqlite_stays_the_default(db):
    assert type(db) is Database or os.environ.get("ENSEMBLE_TEST_POSTGRES") == "1"


@pytest.mark.parametrize(("version", "says"), [((3, 13, 0), "needs Python 3.12 or older"), ((3, 12, 7), "pip install")])
def test_embedded_postgres_without_pgserver_says_what_to_do(monkeypatch, version, says):
    """pgserver has no Python 3.13 wheels, so the ``postgres`` extra skips it there (pyproject.toml)."""
    import types

    from ensemble.server.storage import postgres

    monkeypatch.setitem(__import__("sys").modules, "pgserver", None)  # an import of it fails
    info = types.SimpleNamespace(major=version[0], minor=version[1])
    monkeypatch.setattr(postgres, "sys", types.SimpleNamespace(version_info=_Version(version, info)))
    with pytest.raises(RuntimeError, match=says):
        postgres.PostgresDatabase.__new__(postgres.PostgresDatabase)._start_embedded("/nowhere")


class _Version(tuple):
    def __new__(cls, version, info):
        made = super().__new__(cls, version)
        made.major, made.minor = info.major, info.minor
        return made
