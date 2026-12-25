"""The metastore: catalog, permissions, jobs and the task queue, in SQLite (one VM) or Postgres (several VMs).

All other code writes one kind of SQL, with ``?`` for values, that both databases understand (``postgres.py`` translates
the little that differs). ``tx()`` lets one writer in at a time on both, so what a transaction has read stays true until
it ends.
"""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg2

from .sqlite import Sqlite
from .store_schema import DDL, SCHEMA_VERSION

INTEGRITY = (sqlite3.IntegrityError, psycopg2.IntegrityError)  # a row that is there already, or is referred to


def utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Metastore:
    def __init__(self, path: Path, url: str = ""):
        if url:
            from .postgres import Postgres

            self.db = Postgres(url)
        else:
            self.db = Sqlite(Path(path))
        self.shared = bool(url)  # processes on other machines may use it too
        self.register_ddl(DDL)
        self.ensure_columns("lineage", dict.fromkeys(("run_id", "task_key", "path", "cell"), "TEXT"))
        self.register_ddl("CREATE INDEX IF NOT EXISTS idx_lineage_run ON lineage(run_id);")
        self._first("schema_version", str(SCHEMA_VERSION))
        self.installation = self._first("installation", uuid.uuid4().hex[:12])  # the same on every VM of this LiteBricks

    def _first(self, key: str, value: str) -> str:
        """The stored value; the first process ever stores its own."""
        read = "SELECT value FROM meta WHERE key=?"
        if self.query_one(read, (key,)) is None:
            self.execute("INSERT INTO meta(key, value) VALUES (?, ?) ON CONFLICT DO NOTHING", (key, value))
        return self.query_one(read, (key,))["value"]

    def register_ddl(self, ddl: str) -> None:
        """Let other subsystems (jobs) add their tables to the same database."""
        self.db.create(ddl)

    def ensure_columns(self, table: str, columns: dict[str, str]) -> None:
        """Add columns that an older database does not have yet (``CREATE TABLE IF NOT EXISTS`` never alters)."""
        self.db.add_columns(table, columns)

    def now(self) -> float:
        """Seconds since 1970 by the clock of the database, so that machines whose clocks differ agree on it."""
        return self.db.now()

    def settling(self, seconds: float) -> bool:
        """The database was down until a moment ago. Workers could not report, so silence does not mean dead."""
        return self.now() - self.db.up_since() < seconds

    @contextmanager
    def tx(self) -> Iterator[Any]:
        with self.db.tx() as conn:
            yield conn

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[Any]:
        return self.db.query(sql, tuple(params))

    def query_one(self, sql: str, params: Iterable[Any] = ()) -> Any | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def execute(self, sql: str, params: Iterable[Any] = ()) -> int:
        with self.tx() as conn:
            return conn.execute(sql, tuple(params)).rowcount

    def close(self) -> None:
        self.db.close()

    # ---- cross-cutting helpers -------------------------------------------------
    def audit(
        self, principal: str, action: str, securable: str | None, status: str = "OK", detail: dict | None = None
    ) -> None:
        self.execute(
            "INSERT INTO audit_log(ts, principal, action, securable, status, detail) VALUES (?,?,?,?,?,?)",
            (utcnow(), principal, action, securable, status, json.dumps(detail) if detail else None),
        )

    origin: tuple[str | None, str | None] = (None, None)  # notebook file and cell that this process is running

    def add_lineage(
        self,
        sources: Iterable[str],
        target: str,
        entity_type: str,
        entity_id: str | None = None,
        task_key: str | None = None,
    ) -> None:
        now = utcnow()
        run_id = entity_id if entity_type == "JOB" else None
        if entity_type == "JOB" and task_key is None:
            task_key = os.environ.get("LITEBRICKS_TASK_KEY")  # set by the job runner for the task process
        rows = [
            (s, target, entity_type, entity_id, now, run_id, task_key, *self.origin)
            for s in dict.fromkeys(sources)
            if s != target
        ]
        if not rows and run_id:
            # a job wrote a table that reads nothing from the catalog (e.g. "select 1"): still record the write for the
            # run view, with an empty source that the table-level lineage lists ignore
            rows = [("", target, entity_type, entity_id, now, run_id, task_key, *self.origin)]
        if not rows:
            return
        with self.tx() as conn:
            conn.executemany(
                "INSERT INTO lineage(source, target, entity_type, entity_id, created_at, run_id, task_key, path, cell)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                rows,
            )
