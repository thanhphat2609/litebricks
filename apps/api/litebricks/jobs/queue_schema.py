"""The tables, states and claims of the task queue."""

from __future__ import annotations

from dataclasses import dataclass

RUN_ACTIVE = ("PENDING", "RUNNING")
TASK_ACTIVE = ("PENDING", "QUEUED", "RUNNING")
DDL = """
CREATE TABLE IF NOT EXISTS workers (
    id           TEXT PRIMARY KEY,
    host         TEXT NOT NULL,
    queues       TEXT NOT NULL,
    concurrency  INTEGER NOT NULL,
    started_at   TEXT NOT NULL,
    heartbeat_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS data_checks (
    run_id     TEXT NOT NULL REFERENCES job_runs(id) ON DELETE CASCADE,
    task_key   TEXT NOT NULL,
    name       TEXT NOT NULL,
    bad_rows   INTEGER NOT NULL,
    checked_at TEXT NOT NULL,
    PRIMARY KEY (run_id, task_key, name)
);
CREATE TABLE IF NOT EXISTS alerts (             -- one for each failed run; see upkeep/alerts.py
    run_id     TEXT PRIMARY KEY REFERENCES job_runs(id) ON DELETE CASCADE,
    created_at REAL NOT NULL,
    seen       INTEGER NOT NULL DEFAULT 0,      -- by the owner, in the web app
    sent       INTEGER NOT NULL DEFAULT 0,      -- to the channel
    tries      INTEGER NOT NULL DEFAULT 0,
    next_at    REAL NOT NULL,
    error      TEXT
);
"""
TASK_COLUMNS = {
    "queue": "TEXT",
    "queued_at": "REAL",
    "available_at": "REAL",
    "lease": "TEXT",
    "heartbeat_at": "REAL",
    "lost_workers": "INTEGER NOT NULL DEFAULT 0",
    "engines": "TEXT",
    "wait_seconds": "REAL",  # from being ready to run until a worker took it
    "sql_memory": "INTEGER",  # most bytes used by the process with DuckDB
    "python_memory": "INTEGER",  # and by the one with Polars
}
WORKER_COLUMNS = {"cpus": "INTEGER", "memory_total": "INTEGER", "memory_available": "INTEGER"}
RUN_COLUMNS = {
    "definition": "TEXT",
    "cancel_requested": "INTEGER NOT NULL DEFAULT 0",
    "repairs": "INTEGER NOT NULL DEFAULT 0",
}


@dataclass(frozen=True)
class Claim:
    """One task attempt that a worker may run while it holds the lease."""

    lease: str
    run: dict  # id, job_id, run_as, parameters
    task: dict  # the task definition as it was when the run was submitted
    attempt: int
    timeout: int | None

    @property
    def key(self) -> str:
        return self.task["task_key"]
