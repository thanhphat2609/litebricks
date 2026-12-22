"""The tables of jobs, tasks and runs in the metastore."""

from __future__ import annotations

DDL = """
CREATE TABLE IF NOT EXISTS jobs (
    id                  TEXT PRIMARY KEY,
    name                TEXT NOT NULL,
    description         TEXT,
    owner               TEXT NOT NULL,
    cron                TEXT,
    timezone            TEXT NOT NULL DEFAULT 'UTC',
    schedule_paused     INTEGER NOT NULL DEFAULT 0,
    max_concurrent_runs INTEGER NOT NULL DEFAULT 1,
    timeout_seconds     INTEGER,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS job_tasks (
    job_id              TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    task_key            TEXT NOT NULL,
    file_path           TEXT NOT NULL,
    parameters          TEXT NOT NULL DEFAULT '{}',
    depends_on          TEXT NOT NULL DEFAULT '[]',
    max_retries         INTEGER NOT NULL DEFAULT 0,
    retry_delay_seconds INTEGER NOT NULL DEFAULT 0,
    timeout_seconds     INTEGER,
    position            INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (job_id, task_key)
);
CREATE TABLE IF NOT EXISTS job_runs (
    id            TEXT PRIMARY KEY,
    job_id        TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    status        TEXT NOT NULL,
    trigger       TEXT NOT NULL,
    run_as        TEXT NOT NULL,
    parameters    TEXT NOT NULL DEFAULT '{}',
    scheduled_for TEXT,
    created_at    TEXT NOT NULL,
    started_at    TEXT,
    ended_at      TEXT,
    message       TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_runs_schedule ON job_runs(job_id, scheduled_for) WHERE scheduled_for IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_runs_job ON job_runs(job_id, created_at DESC);
CREATE TABLE IF NOT EXISTS task_runs (
    run_id      TEXT NOT NULL REFERENCES job_runs(id) ON DELETE CASCADE,
    task_key    TEXT NOT NULL,
    status      TEXT NOT NULL,
    attempt     INTEGER NOT NULL DEFAULT 0,
    started_at  TEXT,
    ended_at    TEXT,
    exit_code   INTEGER,
    message     TEXT,
    PRIMARY KEY (run_id, task_key)
);
"""
