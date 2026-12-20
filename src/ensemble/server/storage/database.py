"""SQLite connection management: one serialized connection, WAL mode, migrations, transactions.

A single connection behind a re-entrant lock is deliberate: writes are tiny (a few rows per agent
tool call), SQLite in WAL mode handles that rate comfortably, and serializing in-process removes a
whole class of locking bugs. ``transaction()`` holds the lock for its duration, so a read followed
by a write inside it is atomic with respect to every other request.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any

from .schema import JSON_COLUMNS, MIGRATIONS

Row = dict[str, Any]
Params = Sequence[Any]


def _encode(value: Any) -> Any:
    if isinstance(value, (list, dict)):
        return json.dumps(value, separators=(",", ":"))
    return value


def _decode(row: sqlite3.Row) -> Row:
    out: Row = {}
    for key in row.keys():  # noqa: SIM118 (sqlite3.Row is not a mapping)
        value = row[key]
        if key in JSON_COLUMNS and isinstance(value, str):
            with contextlib.suppress(ValueError):
                value = json.loads(value)
        out[key] = value
    return out


class Database:
    def __init__(self, path: str = ":memory:") -> None:
        self.path = path
        self._lock = threading.RLock()
        self._listeners: list[Callable[[], None]] = []
        self._dirty = False
        """Rows were written since the last commit notification."""
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA busy_timeout = 5000")
        if path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.execute("PRAGMA synchronous = NORMAL")
        self._migrate()

    def _migrate(self) -> None:
        with self._lock:
            version = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
            if version >= len(MIGRATIONS):
                return
            self._conn.execute(
                "PRAGMA foreign_keys = OFF"
            )  # a rebuilt table must not cascade (sqlite.org/lang_altertable)
            try:
                for number, script in enumerate(MIGRATIONS[version:], start=version + 1):
                    self._conn.executescript(f"BEGIN;{script};PRAGMA user_version = {number};COMMIT;")
                broken = self._conn.execute("PRAGMA foreign_key_check").fetchall()
                if broken:
                    raise sqlite3.IntegrityError(f"migration left {len(broken)} broken references")
            finally:
                self._conn.execute("PRAGMA foreign_keys = ON")

    @property
    def schema_version(self) -> int:
        with self._lock:
            return int(self._conn.execute("PRAGMA user_version").fetchone()[0])

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Atomic unit of work. Re-entrant: nested calls join the outer transaction."""
        with self._lock:
            if self._conn.in_transaction:
                yield
                return
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield
            except BaseException:
                self._conn.execute("ROLLBACK")
                self._dirty = False
                raise
            self._conn.execute("COMMIT")
        self._notify_commit()

    def on_commit(self, listener: Callable[[], None]) -> None:
        """Call *listener* after every commit that wrote rows (from the writing thread, outside the lock).

        Live streams use this to wake up as soon as there is something new to read instead of polling.
        A listener must be quick and must not raise.
        """
        self._listeners.append(listener)

    def _wrote(self) -> bool:
        """Record a write (caller holds the lock); ``True`` if it is already committed (autocommit)."""
        self._dirty = True
        return not self._conn.in_transaction

    def _notify_commit(self) -> None:
        if not self._dirty:
            return
        self._dirty = False
        for listener in self._listeners:
            listener()

    # ------------------------------------------------------------------ queries

    def execute(self, sql: str, params: Params = ()) -> int:
        """Run a statement; returns the number of affected rows."""
        with self._lock:
            count = self._conn.execute(sql, [_encode(p) for p in params]).rowcount
            committed = count > 0 and self._wrote()
        if committed:
            self._notify_commit()
        return count

    def one(self, sql: str, params: Params = ()) -> Row | None:
        with self._lock:
            row = self._conn.execute(sql, [_encode(p) for p in params]).fetchone()
        return _decode(row) if row is not None else None

    def all(self, sql: str, params: Params = ()) -> list[Row]:
        with self._lock:
            rows = self._conn.execute(sql, [_encode(p) for p in params]).fetchall()
        return [_decode(r) for r in rows]

    def scalar(self, sql: str, params: Params = ()) -> Any:
        with self._lock:
            row = self._conn.execute(sql, [_encode(p) for p in params]).fetchone()
        return row[0] if row is not None else None

    def insert(self, table: str, values: Mapping[str, Any]) -> int:
        """Insert one row; returns its ``rowid``. *table* and column names come from code, never input."""
        columns = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        with self._lock:
            cursor = self._conn.execute(
                f"INSERT INTO {table} ({columns}) VALUES ({marks})",
                [_encode(v) for v in values.values()],
            )
            committed = self._wrote()
        if committed:
            self._notify_commit()
        return int(cursor.lastrowid or 0)

    def update(self, table: str, key: str, key_value: Any, values: Mapping[str, Any]) -> int:
        if not values:
            return 0
        assignments = ", ".join(f"{column} = ?" for column in values)
        return self.execute(
            f"UPDATE {table} SET {assignments} WHERE {key} = ?",
            [*values.values(), key_value],
        )

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def placeholders(values: Sequence[Any]) -> str:
    """``?, ?, ?`` for an ``IN (...)`` clause."""
    return ", ".join("?" for _ in values)
