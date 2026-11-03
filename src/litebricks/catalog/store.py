"""SQLite-backed metastore. One connection per operation (WAL mode), explicit transactions."""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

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
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Metastore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_lock = threading.Lock()
        self._extra_ddl: list[str] = []
        with self._init_lock:
            conn = self._connect()
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.executescript(DDL)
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
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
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
    def audit(self, principal: str, action: str, securable: str | None, status: str = "OK",
              detail: dict | None = None) -> None:
        self.execute(
            "INSERT INTO audit_log(ts, principal, action, securable, status, detail) VALUES (?,?,?,?,?,?)",
            (utcnow(), principal, action, securable, status, json.dumps(detail) if detail else None),
        )

    def add_lineage(self, sources: Iterable[str], target: str, entity_type: str,
                    entity_id: str | None = None) -> None:
        now = utcnow()
        rows = [(s, target, entity_type, entity_id, now) for s in dict.fromkeys(sources) if s != target]
        if not rows:
            return
        with self.tx() as conn:
            conn.executemany(
                "INSERT INTO lineage(source, target, entity_type, entity_id, created_at) VALUES (?,?,?,?,?)",
                rows,
            )
