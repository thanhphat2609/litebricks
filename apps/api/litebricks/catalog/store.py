"""SQLite-backed metastore. One connection per operation (WAL mode), explicit transactions."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1

DDL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS principals (
    name        TEXT PRIMARY KEY,
    kind        TEXT NOT NULL CHECK (kind IN ('USER','GROUP')),
    is_admin    INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS group_members (
    group_name  TEXT NOT NULL REFERENCES principals(name) ON DELETE CASCADE,
    member      TEXT NOT NULL REFERENCES principals(name) ON DELETE CASCADE,
    PRIMARY KEY (group_name, member)
);

CREATE TABLE IF NOT EXISTS catalogs (
    name        TEXT PRIMARY KEY,
    owner       TEXT NOT NULL,
    comment     TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS schemas (
    catalog     TEXT NOT NULL REFERENCES catalogs(name) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    owner       TEXT NOT NULL,
    comment     TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (catalog, name)
);
CREATE TABLE IF NOT EXISTS tables (
    catalog         TEXT NOT NULL,
    schema_name     TEXT NOT NULL,
    name            TEXT NOT NULL,
    table_type      TEXT NOT NULL CHECK (table_type IN ('MANAGED','EXTERNAL','VIEW')),
    data_format     TEXT NOT NULL DEFAULT 'DELTA',
    storage_location TEXT,
    view_definition TEXT,
    owner           TEXT NOT NULL,
    comment         TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    PRIMARY KEY (catalog, schema_name, name),
    FOREIGN KEY (catalog, schema_name) REFERENCES schemas(catalog, name) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS volumes (
    catalog         TEXT NOT NULL,
    schema_name     TEXT NOT NULL,
    name            TEXT NOT NULL,
    volume_type     TEXT NOT NULL CHECK (volume_type IN ('MANAGED','EXTERNAL')),
    storage_location TEXT NOT NULL,
    owner           TEXT NOT NULL,
    comment         TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    PRIMARY KEY (catalog, schema_name, name),
    FOREIGN KEY (catalog, schema_name) REFERENCES schemas(catalog, name) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS connections (
    name            TEXT PRIMARY KEY,
    connection_type TEXT NOT NULL CHECK (connection_type IN ('mysql','sqlserver','postgres','sqlite')),
    options         TEXT NOT NULL DEFAULT '{}',
    secret          TEXT,
    owner           TEXT NOT NULL,
    comment         TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS grants (
    securable_type  TEXT NOT NULL,
    securable_name  TEXT NOT NULL,
    principal       TEXT NOT NULL,
    privilege       TEXT NOT NULL,
    granted_by      TEXT NOT NULL,
    granted_at      TEXT NOT NULL,
    PRIMARY KEY (securable_type, securable_name, principal, privilege)
);
CREATE INDEX IF NOT EXISTS idx_grants_principal ON grants(principal);

CREATE TABLE IF NOT EXISTS lineage (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source      TEXT NOT NULL,
    target      TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id   TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lineage_target ON lineage(target);
CREATE INDEX IF NOT EXISTS idx_lineage_source ON lineage(source);

CREATE TABLE IF NOT EXISTS audit_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT NOT NULL,
    principal   TEXT NOT NULL,
    action      TEXT NOT NULL,
    securable   TEXT,
    status      TEXT NOT NULL,
    detail      TEXT
);

CREATE TABLE IF NOT EXISTS query_history (
    id          TEXT PRIMARY KEY,
    principal   TEXT NOT NULL,
    statement   TEXT NOT NULL,
    status      TEXT NOT NULL,
    error       TEXT,
    row_count   INTEGER,
    duration_ms INTEGER,
    started_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_qh_started ON query_history(started_at DESC);

CREATE TABLE IF NOT EXISTS tokens (
    token_hash  TEXT PRIMARY KEY,
    principal   TEXT NOT NULL REFERENCES principals(name) ON DELETE CASCADE,
    comment     TEXT,
    created_at  TEXT NOT NULL,
    expires_at  TEXT
);
"""


def utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Metastore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_lock = threading.Lock()
        with self._init_lock:
            conn = self._connect()
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.executescript(DDL)
                have = {r["name"] for r in conn.execute("PRAGMA table_info(lineage)")}
                for col in (
                    "run_id",
                    "task_key",
                    "path",
                    "cell",
                ):  # which job run, task, file and notebook cell wrote it
                    if col not in have:
                        conn.execute(f"ALTER TABLE lineage ADD COLUMN {col} TEXT")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_lineage_run ON lineage(run_id)")
                conn.execute(
                    "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)",
                    (str(SCHEMA_VERSION),),
                )
                conn.commit()
            finally:
                conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def ensure_columns(self, table: str, columns: dict[str, str]) -> None:
        """Add columns that an older database file does not have yet (``CREATE TABLE IF NOT EXISTS`` never alters)."""
        conn = self._connect()
        try:
            have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
            for col, decl in columns.items():
                if col not in have:
                    try:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
                    except sqlite3.OperationalError as e:
                        if "duplicate column" not in str(e):  # the server and a worker may start at the same moment
                            raise
        finally:
            conn.close()

    def register_ddl(self, ddl: str) -> None:
        """Let other subsystems (jobs) add their tables to the same database."""
        conn = self._connect()
        try:
            conn.executescript(ddl)
        finally:
            conn.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            with suppress(sqlite3.Error):
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        conn = self._connect()
        try:
            return conn.execute(sql, tuple(params)).fetchall()
        finally:
            conn.close()

    def query_one(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Row | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def execute(self, sql: str, params: Iterable[Any] = ()) -> int:
        with self.tx() as conn:
            return conn.execute(sql, tuple(params)).rowcount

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
