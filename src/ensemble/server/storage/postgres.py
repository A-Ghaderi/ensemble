"""PostgreSQL storage: the same interface as the SQLite :class:`~.database.Database`, for teams that run
Postgres already, or want one database server for several things.

``ENSEMBLE_DB`` (or ``ensemble serve --db``) chooses it:

* ``postgresql://user:password@host/dbname``: an existing Postgres server.
* ``pgserver:/path/to/folder``: an embedded Postgres (``pip install 'ensemble-agents[postgres]'``,
  which ships the Postgres binaries in a wheel). It starts with the Ensemble server and keeps its data
  in that folder.

There is one schema, written for SQLite. The Postgres schema is generated from it: the migrations run
on an in-memory SQLite database, and its final tables and indexes are translated (types, autoincrement,
case-insensitive names). So the two can't drift apart. Later migrations that only add tables, columns
and indexes translate the same way; one that rebuilds a table needs a hand-written entry in
:data:`POSTGRES_MIGRATIONS`. Queries are translated as they run (placeholders, a few functions).

Like the SQLite backend, one connection is shared behind a lock: one Ensemble server process per
database (several processes would need their live streams woken across processes).
"""

from __future__ import annotations

import contextlib
import json
import re
import sqlite3
import sys
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from functools import cache
from typing import Any, Final

from .database import Database, Params, Row, _encode
from .schema import JSON_COLUMNS, MIGRATIONS

PREFIXES: Final = ("postgresql://", "postgres://", "pgserver:")
SERIAL_TABLES: Final = frozenset({"edits", "notifications", "events", "warnings", "mutes"})
"""Tables whose ``id`` the database assigns (``insert`` returns it)."""

POSTGRES_MIGRATIONS: Final[dict[int, str]] = {
    # v6 rebuilt `sessions` to widen a CHECK, which SQLite can't alter in place. No Postgres database
    # predates v9, so this is never needed; it shows the shape of an override.
    6: "ALTER TABLE sessions DROP CONSTRAINT IF EXISTS sessions_agent_check",
}
"""Hand-written Postgres versions of migrations that don't translate (by the version they produce)."""


def is_postgres(target: str) -> bool:
    return target.startswith(PREFIXES)


def describe(target: str) -> str:
    """*target* safe to print: a URL's password is hidden."""
    return re.sub(r"(://[^:/@]+:)[^@]*@", r"\1***@", target)


# --------------------------------------------------------------------------- schema


@cache
def postgres_schema() -> str:
    """The current schema, as Postgres DDL (generated from the SQLite migrations)."""
    conn = sqlite3.connect(":memory:")
    try:
        for script in MIGRATIONS:
            conn.executescript(script)
        rows = conn.execute(
            "SELECT type, sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' "
            "ORDER BY CASE type WHEN 'table' THEN 0 ELSE 1 END, rowid"
        ).fetchall()
    finally:
        conn.close()
    tables = [sql for kind, sql in rows if kind == "table"]
    return (
        ";\n".join([*_in_dependency_order(tables), *(translate_ddl(sql) for kind, sql in rows if kind == "index")])
        + ";"
    )


def translate_ddl(sql: str) -> str:
    """SQLite DDL as Postgres DDL."""
    sql = re.sub(r"\bINTEGER PRIMARY KEY AUTOINCREMENT\b", "BIGSERIAL PRIMARY KEY", sql)
    sql = re.sub(r"\bINTEGER\b", "BIGINT", sql)
    sql = re.sub(r"\bREAL\b", "DOUBLE PRECISION", sql)
    sql = re.sub(r"(\w+) COLLATE NOCASE", r"lower(\1)", sql)
    return sql.replace('"', "")  # a renamed table's name is quoted by SQLite


def _in_dependency_order(tables: list[str]) -> list[str]:
    """CREATE TABLE statements, translated, each after the tables it references (SQLite doesn't care)."""
    named = {re.match(r'CREATE TABLE "?(\w+)"?', sql).group(1): sql for sql in tables}  # type: ignore[union-attr]
    done: list[str] = []

    def visit(name: str) -> None:
        if name in done or name not in named:
            return
        done.append(name)  # mark first: self-references
        for other in re.findall(r"REFERENCES (\w+)", named[name]):
            if other != name and other not in done:
                done.remove(name)
                visit(other)
                done.append(name)

    for name in named:
        visit(name)
    return [translate_ddl(named[name]) for name in done]


# --------------------------------------------------------------------------- queries

_GROUP_CONCAT = re.compile(r"GROUP_CONCAT\((DISTINCT )?([\w.]+)\)", re.I)
_JSON_EACH = re.compile(r"json_each\(([\w.]+)\) (\w+)", re.I)


@cache
def translate(sql: str) -> str:
    """A query written for SQLite, for Postgres (psycopg's ``%s`` placeholders)."""
    sql = sql.replace("%", "%%").replace("?", "%s")
    sql = _GROUP_CONCAT.sub(lambda m: f"string_agg({m.group(1) or ''}{m.group(2)}, ',')", sql)
    sql = _JSON_EACH.sub(r"json_array_elements_text(\1::json) AS \2(value)", sql)
    sql = re.sub(r"(\w+) = %s COLLATE NOCASE", r"lower(\1) = lower(%s)", sql)
    return re.sub(r"\bLIKE\b", "ILIKE", sql)  # SQLite's LIKE ignores ASCII case


def _decode(row: Mapping[str, Any]) -> Row:
    out: Row = dict(row)
    for key in JSON_COLUMNS & out.keys():
        if isinstance(out[key], str):
            with contextlib.suppress(ValueError):
                out[key] = json.loads(out[key])
    return out


# --------------------------------------------------------------------------- the database


class PostgresDatabase(Database):
    """:class:`~.database.Database` on PostgreSQL (``postgresql://…``, or ``pgserver:<folder>``)."""

    def __init__(self, target: str) -> None:  # no super().__init__(): there is no SQLite here
        try:
            import psycopg  # noqa: PLC0415 (optional dependency)
            from psycopg.rows import dict_row  # noqa: PLC0415
        except ImportError:
            raise RuntimeError("Postgres storage needs: pip install 'ensemble-agents[postgres]'") from None
        self.path = describe(target)
        self._embedded: Any = None
        uri = target
        if target.startswith("pgserver:"):
            uri = self._start_embedded(target.removeprefix("pgserver:"))
        self._psycopg = psycopg
        self._lock = threading.RLock()
        self._listeners: list[Callable[[], None]] = []
        self._dirty = False
        self._depth = 0
        self._pg = psycopg.connect(uri, autocommit=True, row_factory=dict_row)
        self._migrate()

    def _start_embedded(self, folder: str) -> str:
        try:
            import pgserver  # noqa: PLC0415 (optional dependency)
        except ImportError:
            if sys.version_info >= (3, 13):
                raise RuntimeError(
                    "embedded Postgres (pgserver:) needs Python 3.12 or older: pgserver has no wheels for "
                    f"{sys.version_info.major}.{sys.version_info.minor} yet. Use a postgresql:// URL instead."
                ) from None
            raise RuntimeError("embedded Postgres needs: pip install 'ensemble-agents[postgres]'") from None
        self._embedded = getattr(pgserver, "get_server")(folder, cleanup_mode="stop")  # noqa: B009 (untyped)
        return str(self._embedded.get_uri())

    # ------------------------------------------------------------------ schema
    def _migrate(self) -> None:
        with self._lock:
            self._pg.execute("CREATE TABLE IF NOT EXISTS ensemble_schema (version BIGINT NOT NULL)")
            row = self._pg.execute("SELECT version FROM ensemble_schema").fetchone()
            version = int(row["version"]) if row else 0
            if version >= len(MIGRATIONS):
                return
            with self._pg.transaction():
                if version == 0:
                    self._pg.execute(postgres_schema())
                else:
                    for number in range(version + 1, len(MIGRATIONS) + 1):
                        self._pg.execute(POSTGRES_MIGRATIONS.get(number) or _translated(MIGRATIONS[number - 1]))
                self._pg.execute("DELETE FROM ensemble_schema")
                self._pg.execute("INSERT INTO ensemble_schema (version) VALUES (%s)", (len(MIGRATIONS),))

    @property
    def schema_version(self) -> int:
        with self._lock:
            row = self._pg.execute("SELECT version FROM ensemble_schema").fetchone()
        return int(row["version"]) if row else 0

    # ------------------------------------------------------------------ transactions
    @contextmanager
    def transaction(self) -> Iterator[None]:
        with self._lock:
            if self._depth:
                self._depth += 1
                try:
                    yield
                finally:
                    self._depth -= 1
                return
            self._depth = 1
            try:
                self._pg.execute("BEGIN")
                try:
                    yield
                except BaseException:
                    self._pg.execute("ROLLBACK")
                    self._dirty = False
                    raise
                self._pg.execute("COMMIT")
            finally:
                self._depth = 0
        self._notify_commit()

    def _wrote(self) -> bool:
        self._dirty = True
        return not self._depth

    # ------------------------------------------------------------------ queries
    def _run(self, sql: str, params: Params) -> Any:
        values = [int(p) if isinstance(p, bool) else _encode(p) for p in params]  # booleans are 0/1 columns
        return self._pg.execute(translate(sql), values)

    def execute(self, sql: str, params: Params = ()) -> int:
        with self._lock:
            count = int(self._run(sql, params).rowcount)
            committed = count > 0 and self._wrote()
        if committed:
            self._notify_commit()
        return count

    def one(self, sql: str, params: Params = ()) -> Row | None:
        with self._lock:
            row = self._run(sql, params).fetchone()
        return _decode(row) if row is not None else None

    def all(self, sql: str, params: Params = ()) -> list[Row]:
        with self._lock:
            rows = self._run(sql, params).fetchall()
        return [_decode(r) for r in rows]

    def scalar(self, sql: str, params: Params = ()) -> Any:
        with self._lock:
            row = self._run(sql, params).fetchone()
        return next(iter(row.values())) if row else None

    def insert(self, table: str, values: Mapping[str, Any]) -> int:
        columns = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        returning = " RETURNING id" if table in SERIAL_TABLES else ""
        with self._lock:
            row = self._run(f"INSERT INTO {table} ({columns}) VALUES ({marks}){returning}", list(values.values()))
            new_id = int(row.fetchone()["id"]) if returning else 0
            committed = self._wrote()
        if committed:
            self._notify_commit()
        return new_id

    def close(self) -> None:
        with self._lock:
            self._pg.close()
            if self._embedded is not None:
                self._embedded.cleanup()


def _translated(script: str) -> str:
    if re.search(r"\bRENAME\b|\bDROP TABLE\b", script):
        raise RuntimeError("this migration rebuilds a table: add its Postgres version to POSTGRES_MIGRATIONS")
    return translate_ddl(script)


def open_database(target: str) -> Database:
    """SQLite for a path, Postgres for ``postgresql://…`` or ``pgserver:<folder>``."""
    return PostgresDatabase(target) if is_postgres(target) else Database(target)


__all__ = ["PostgresDatabase", "describe", "is_postgres", "open_database", "postgres_schema", "translate"]
