"""The task queue: every run's state lives in the metastore, so any process can move it forward.

States
------
* run:  ``PENDING`` (waits for a free slot of its job) -> ``RUNNING`` -> ``SUCCESS`` / ``FAILED`` / ``CANCELED``
* task: ``PENDING`` (waits for other tasks) -> ``QUEUED`` (waits for a worker) -> ``RUNNING`` -> ``SUCCESS`` / ``FAILED`` /
  ``TIMED_OUT`` / ``CANCELED`` / ``SKIPPED``

A worker *claims* a task and gets a *lease*, which it keeps alive with heartbeats. If the heartbeats stop (the worker was
killed), the task goes back to the queue. Results are only accepted from the worker that holds the lease, so a worker that was
thought dead cannot overwrite the result of the one that replaced it. A task can therefore run twice: writes must be repeatable.

Every change is one ``BEGIN IMMEDIATE`` transaction on SQLite, so there is no special "master" process.
"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from dataclasses import dataclass

from ..catalog.store import Metastore, utcnow

RUN_ACTIVE = ("PENDING", "RUNNING")
TASK_ACTIVE = ("PENDING", "QUEUED", "RUNNING")
MAX_LOST_WORKERS = 3        # a task that keeps taking its worker down must not do so for ever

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
"""
TASK_COLUMNS = {"queue": "TEXT", "queued_at": "REAL", "available_at": "REAL", "lease": "TEXT", "heartbeat_at": "REAL",
                "lost_workers": "INTEGER NOT NULL DEFAULT 0", "engines": "TEXT"}
RUN_COLUMNS = {"definition": "TEXT", "cancel_requested": "INTEGER NOT NULL DEFAULT 0",
               "repairs": "INTEGER NOT NULL DEFAULT 0"}


@dataclass(frozen=True)
class Claim:
    """One task attempt that a worker may run while it holds the lease."""
    lease: str
    run: dict           # id, job_id, run_as, parameters
    task: dict          # the task definition as it was when the run was submitted
    attempt: int
    timeout: int | None

    @property
    def key(self) -> str:
        return self.task["task_key"]


class TaskQueue:
    def __init__(self, store: Metastore, lease_seconds: float = 30.0):
        self.store = store
        self.lease_seconds = lease_seconds
        store.register_ddl(DDL)
        store.ensure_columns("task_runs", TASK_COLUMNS)
        store.ensure_columns("job_runs", RUN_COLUMNS)
        store.register_ddl("CREATE INDEX IF NOT EXISTS idx_task_runs_status ON task_runs(status);"
                           "CREATE INDEX IF NOT EXISTS idx_job_runs_status ON job_runs(status);")

    # ================================================================== submitting
    def submit(self, run_id: str, job: dict, trigger: str, parameters: dict, scheduled_for: str | None) -> None:
        """Store a run with a copy of the job definition (later edits of the job do not change it) and start it if possible."""
        with self.store.tx() as c:
            c.execute("INSERT INTO job_runs(id, job_id, status, trigger, run_as, parameters, scheduled_for, created_at,"
                      " yaml_path, yaml_sha, definition) VALUES (?,?,'PENDING',?,?,?,?,?,?,?,?)",
                      (run_id, job["id"], trigger, job["owner"], json.dumps(parameters), scheduled_for, utcnow(),
                       job["yaml_path"], job["yaml_sha"],
                       json.dumps({"tasks": job["tasks"], "timeout_seconds": job["timeout_seconds"]})))
            c.executemany("INSERT INTO task_runs(run_id, task_key, status, queue) VALUES (?,?,'PENDING',?)",
                          [(run_id, t["task_key"], t["queue"]) for t in job["tasks"]])
            self._admit(c, job["id"])

    def cancel(self, run_id: str) -> None:
        """Waiting tasks are canceled now; running ones when their worker notices (about a second)."""
        with self.store.tx() as c:
            c.execute("UPDATE job_runs SET cancel_requested=1 WHERE id=? AND status IN ('PENDING','RUNNING')", (run_id,))
            self._advance(c, run_id)

    def repair(self, run_id: str) -> list[str]:
        """Run the tasks of a finished run again that did not succeed. The others keep their results. Returns the task keys."""
        with self.store.tx() as c:
            run = c.execute("SELECT * FROM job_runs WHERE id=?", (run_id,)).fetchone()
            keys = [r["task_key"] for r in c.execute(
                "SELECT task_key FROM task_runs WHERE run_id=? AND status<>'SUCCESS'", (run_id,))]
            if run["status"] in RUN_ACTIVE or run["definition"] is None or not keys:
                return []
            marks = ",".join("?" * len(keys))
            c.execute("UPDATE task_runs SET status='PENDING', attempt=0, lost_workers=0, started_at=NULL, ended_at=NULL,"
                      f" exit_code=NULL, message=NULL, lease=NULL WHERE run_id=? AND task_key IN ({marks})", (run_id, *keys))
            c.execute(f"DELETE FROM data_checks WHERE run_id=? AND task_key IN ({marks})", (run_id, *keys))
            c.execute("UPDATE job_runs SET status='PENDING', ended_at=NULL, message=NULL, cancel_requested=0,"
                      " repairs=repairs+1 WHERE id=?", (run_id,))
            self._admit(c, run["job_id"])
        return keys

    # ================================================================== the state machine (inside a transaction)
    def _admit(self, c: sqlite3.Connection, job_id: str) -> None:
        """Start waiting runs of a job, oldest first, up to its max_concurrent_runs."""
        job = c.execute("SELECT max_concurrent_runs n FROM jobs WHERE id=?", (job_id,)).fetchone()
        running = c.execute("SELECT COUNT(*) n FROM job_runs WHERE job_id=? AND status='RUNNING'", (job_id,)).fetchone()["n"]
        free = max(0, (job["n"] if job else 0) - running)
        for r in c.execute("SELECT id FROM job_runs WHERE job_id=? AND status='PENDING' ORDER BY rowid LIMIT ?",
                           (job_id, free)).fetchall():
            c.execute("UPDATE job_runs SET status='RUNNING', started_at=? WHERE id=?", (utcnow(), r["id"]))
            self._advance(c, r["id"])

    def _advance(self, c: sqlite3.Connection, run_id: str) -> None:
        """Queue the tasks whose dependencies are done, skip those that cannot run, and finish the run after its last task."""
        run = c.execute("SELECT * FROM job_runs WHERE id=?", (run_id,)).fetchone()
        if run is None or run["status"] not in RUN_ACTIVE:
            return
        now = utcnow()
        if run["definition"] is None:       # submitted by a version without the queue
            c.execute("UPDATE task_runs SET status='FAILED', ended_at=? WHERE run_id=? AND status IN ('PENDING','RUNNING')",
                      (now, run_id))
            return self._finish(c, run, "FAILED", "Interrupted by an upgrade; run it again")
        if run["cancel_requested"]:
            c.execute("UPDATE task_runs SET status='CANCELED', ended_at=?, message='Run canceled'"
                      " WHERE run_id=? AND status IN ('PENDING','QUEUED')", (now, run_id))
        elif run["status"] == "PENDING":
            return
        state = {r["task_key"]: r["status"] for r in
                 c.execute("SELECT task_key, status FROM task_runs WHERE run_id=?", (run_id,))}
        waiting = [t for t in json.loads(run["definition"])["tasks"] if state[t["task_key"]] == "PENDING"]
        moved = True
        while moved:            # a skipped task can make the next one skippable
            moved = False
            for t in list(waiting):
                deps = [state[d] for d in t["depends_on"]]
                if any(d in TASK_ACTIVE for d in deps):
                    continue
                waiting.remove(t)
                moved = True
                key = t["task_key"]
                if any(d != "SUCCESS" for d in deps):
                    state[key] = "SKIPPED"
                    c.execute("UPDATE task_runs SET status='SKIPPED', ended_at=?, message='Upstream task did not succeed'"
                              " WHERE run_id=? AND task_key=?", (now, run_id, key))
                else:
                    state[key] = "QUEUED"
                    c.execute("UPDATE task_runs SET status='QUEUED', queued_at=?, available_at=? WHERE run_id=? AND task_key=?",
                              (time.time(), time.time(), run_id, key))
        final = set(state.values())
        if final & set(TASK_ACTIVE):
            return
        if "CANCELED" in final:
            self._finish(c, run, "CANCELED", None)
        else:
            self._finish(c, run, "FAILED" if final & {"FAILED", "TIMED_OUT"} else "SUCCESS", None)

    def _finish(self, c: sqlite3.Connection, run: sqlite3.Row, status: str, message: str | None) -> None:
        c.execute("UPDATE job_runs SET status=?, ended_at=?, message=COALESCE(?, message) WHERE id=?",
                  (status, utcnow(), message, run["id"]))
        self._admit(c, run["job_id"])

    # ================================================================== worker side
    def claim(self, worker_id: str, host: str, queues: list[str]) -> Claim | None:
        """Take the task that has waited longest in one of these queues, or None."""
        marks = ",".join("?" * len(queues))
        find = (f"SELECT rowid, * FROM task_runs WHERE status='QUEUED' AND queue IN ({marks}) AND available_at<=?"
                " ORDER BY queued_at, rowid LIMIT 1")
        if self.store.query_one(find, (*queues, time.time())) is None:      # cheap check without a write lock
            return None
        with self.store.tx() as c:
            t = c.execute(find, (*queues, time.time())).fetchone()
            if t is None:
                return None
            run = c.execute("SELECT * FROM job_runs WHERE id=?", (t["run_id"],)).fetchone()
            definition = json.loads(run["definition"])
            task = next(x for x in definition["tasks"] if x["task_key"] == t["task_key"])
            lease, attempt = uuid.uuid4().hex, t["attempt"] + 1
            attempts = task["max_retries"] + 1
            c.execute("UPDATE task_runs SET status='RUNNING', attempt=?, started_at=?, ended_at=NULL, exit_code=NULL,"
                      " message=?, lease=?, heartbeat_at=?, worker=?, host=? WHERE rowid=?",
                      (attempt, utcnow(), f"Attempt {attempt}/{attempts}" if attempts > 1 else None,
                       lease, time.time(), worker_id, host, t["rowid"]))
        return Claim(lease=lease, task=task, attempt=attempt,
                     timeout=task["timeout_seconds"] or definition["timeout_seconds"],
                     run={"id": run["id"], "job_id": run["job_id"], "run_as": run["run_as"],
                          "parameters": json.loads(run["parameters"] or "{}")})

    def complete(self, claim: Claim, status: str, exit_code: int | None, message: str | None) -> bool:
        """Report the end of an attempt. False when the lease was lost: the result is ignored."""
        with self.store.tx() as c:
            t = c.execute("SELECT t.rowid, r.cancel_requested FROM task_runs t JOIN job_runs r ON r.id=t.run_id"
                          " WHERE t.lease=? AND t.status='RUNNING'", (claim.lease,)).fetchone()
            if t is None:
                return False
            retry = (status in ("FAILED", "TIMED_OUT") and claim.attempt <= claim.task["max_retries"]
                     and not t["cancel_requested"])
            if retry:
                now = time.time()
                c.execute("UPDATE task_runs SET status='QUEUED', queued_at=?, available_at=?, ended_at=?, exit_code=?,"
                          " message=?, lease=NULL WHERE rowid=?",
                          (now, now + claim.task["retry_delay_seconds"], utcnow(), exit_code,
                           f"Attempt {claim.attempt} failed ({message}); waiting to retry", t["rowid"]))
            else:
                c.execute("UPDATE task_runs SET status=?, ended_at=?, exit_code=?, message=?, lease=NULL WHERE rowid=?",
                          (status, utcnow(), exit_code, message, t["rowid"]))
                self._advance(c, claim.run["id"])
        return True

    def release(self, claim: Claim) -> None:
        """Give a task back (the worker is stopping). It does not count as an attempt."""
        with self.store.tx() as c:
            c.execute("UPDATE task_runs SET status='QUEUED', attempt=attempt-1, available_at=?, started_at=NULL, lease=NULL,"
                      " message='Its worker stopped; waiting for another one' WHERE lease=? AND status='RUNNING'",
                      (time.time(), claim.lease))
            self._advance(c, claim.run["id"])

    def heartbeat(self, leases: list[str]) -> dict[str, str]:
        """Keep leases alive. Returns the ones the worker must stop: ``{lease: "canceled" | "lost"}``."""
        if not leases:
            return {}
        marks = ",".join("?" * len(leases))
        with self.store.tx() as c:
            c.execute(f"UPDATE task_runs SET heartbeat_at=? WHERE status='RUNNING' AND lease IN ({marks})",
                      (time.time(), *leases))
        return self.check(leases)

    def check(self, leases: list[str]) -> dict[str, str]:
        if not leases:
            return {}
        marks = ",".join("?" * len(leases))
        rows = {r["lease"]: r["cancel_requested"] for r in self.store.query(
            "SELECT t.lease, r.cancel_requested FROM task_runs t JOIN job_runs r ON r.id=t.run_id"
            f" WHERE t.status='RUNNING' AND t.lease IN ({marks})", leases)}
        return {k: "canceled" if k in rows else "lost" for k in leases if rows.get(k, 1)}

    def note_script(self, claim: Claim, path: str, sha: str | None, engines: str | None = None) -> None:
        self.store.execute("UPDATE task_runs SET script_path=?, script_sha=?, engines=? WHERE lease=?",
                           (path, sha, engines, claim.lease))

    def note_check(self, run_id: str, task_key: str, name: str, bad_rows: int) -> None:
        self.store.execute("INSERT OR REPLACE INTO data_checks(run_id, task_key, name, bad_rows, checked_at) VALUES (?,?,?,?,?)",
                           (run_id, task_key, name, bad_rows, utcnow()))

    # ================================================================== workers and upkeep
    def register_worker(self, worker_id: str, host: str, queues: list[str], concurrency: int) -> None:
        self.store.execute("INSERT OR REPLACE INTO workers(id, host, queues, concurrency, started_at, heartbeat_at)"
                           " VALUES (?,?,?,?,?,?)",
                           (worker_id, host, ",".join(queues), concurrency, utcnow(), time.time()))

    def worker_alive(self, worker_id: str) -> None:
        self.store.execute("UPDATE workers SET heartbeat_at=? WHERE id=?", (time.time(), worker_id))

    def unregister_worker(self, worker_id: str) -> None:
        self.store.execute("DELETE FROM workers WHERE id=?", (worker_id,))

    def maintain(self) -> int:
        """Requeue tasks of dead workers and forget those workers. Safe to call from any process. Returns tasks taken back."""
        limit = time.time() - self.lease_seconds
        stale = "status='RUNNING' AND (heartbeat_at IS NULL OR heartbeat_at < ?)"
        old = ("SELECT id FROM job_runs WHERE definition IS NULL AND status IN ('PENDING','RUNNING')")
        if (not self.store.query_one(f"SELECT 1 FROM task_runs WHERE {stale}", (limit,))
                and not self.store.query_one("SELECT 1 FROM workers WHERE heartbeat_at < ?", (limit,))
                and not self.store.query_one(old)):
            return 0
        with self.store.tx() as c:
            for r in c.execute(old).fetchall():
                self._advance(c, r["id"])
            c.execute("DELETE FROM workers WHERE heartbeat_at < ?", (limit,))
            rows = c.execute(f"SELECT rowid, run_id, lost_workers FROM task_runs WHERE {stale}", (limit,)).fetchall()
            for t in rows:
                lost = t["lost_workers"] + 1
                if lost >= MAX_LOST_WORKERS:
                    c.execute("UPDATE task_runs SET status='FAILED', ended_at=?, lease=NULL, lost_workers=?, message=?"
                              " WHERE rowid=?",
                              (utcnow(), lost, f"Its worker died {lost} times while running it (out of memory?)", t["rowid"]))
                else:
                    c.execute("UPDATE task_runs SET status='QUEUED', attempt=MAX(attempt-1, 0), available_at=?, lease=NULL,"
                              " started_at=NULL, lost_workers=?, message='Its worker died; waiting for another one'"
                              " WHERE rowid=?", (time.time(), lost, t["rowid"]))
                self._advance(c, t["run_id"])
        return len(rows)

    def status(self, queues: list[str]) -> dict:
        """What the Compute page shows: live workers, and per queue how many tasks wait and run."""
        limit = time.time() - self.lease_seconds
        workers = [{"id": w["id"], "host": w["host"], "queues": w["queues"].split(","), "concurrency": w["concurrency"],
                    "started_at": w["started_at"], "running": w["running"]} for w in self.store.query(
            "SELECT w.*, (SELECT COUNT(*) FROM task_runs t WHERE t.worker=w.id AND t.status='RUNNING')"
            " + (SELECT COUNT(*) FROM nb_sessions n WHERE n.worker=w.id AND n.status='RUNNING') running"
            " FROM workers w WHERE heartbeat_at >= ? ORDER BY id", (limit,))]
        count = {(r["queue"], r["status"]): r["n"] for r in self.store.query(
            "SELECT queue, status, COUNT(*) n FROM task_runs WHERE status IN ('QUEUED','RUNNING') GROUP BY queue, status")}
        names = list(dict.fromkeys([*queues, *(q for w in workers for q in w["queues"])]))
        return {"workers": workers, "queues": [
            {"name": q, "waiting": count.get((q, "QUEUED"), 0), "running": count.get((q, "RUNNING"), 0),
             "slots": sum(w["concurrency"] for w in workers if q in w["queues"])} for q in names]}
