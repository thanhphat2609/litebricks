"""The tables of the catalog. SQLite syntax; ``postgres.py`` translates the types."""

from __future__ import annotations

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
CREATE INDEX IF NOT EXISTS idx_qh_principal ON query_history(principal, started_at DESC);

CREATE TABLE IF NOT EXISTS tokens (
    token_hash  TEXT PRIMARY KEY,
    principal   TEXT NOT NULL REFERENCES principals(name) ON DELETE CASCADE,
    comment     TEXT,
    created_at  TEXT NOT NULL,
    expires_at  TEXT
);
"""
