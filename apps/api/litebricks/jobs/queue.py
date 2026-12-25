"""The task queue: every run's state lives in the metastore, so any process can move it forward.

States
------
* run:  ``PENDING`` (waits for a free slot of its job) -> ``RUNNING`` -> ``SUCCESS`` / ``FAILED`` / ``CANCELED``
* task: ``PENDING`` (waits for other tasks) -> ``QUEUED`` (waits for a worker) -> ``RUNNING`` -> ``SUCCESS`` /
  ``FAILED`` / ``TIMED_OUT`` / ``CANCELED`` / ``SKIPPED``

A worker *claims* a task and gets a *lease*, which it keeps alive with heartbeats. If the heartbeats stop (the worker
was killed), the task goes back to the queue. Results are only accepted from the worker that holds the lease, so a
worker that was thought dead cannot overwrite the result of the one that replaced it. A task can therefore run twice:
writes must be repeatable.

Every change is one transaction, and the metastore lets one writer in at a time, so no process has a special role: any
worker, on any machine, can take the next step.
"""

from __future__ import annotations

import json

from ..catalog.store import Metastore, utcnow
from .leases import Leases
from .load import Load
from .queue_schema import DDL, RUN_ACTIVE, RUN_COLUMNS, TASK_ACTIVE, TASK_COLUMNS, WORKER_COLUMNS
from .routes import DDL as ROUTES


class TaskQueue(Leases, Load):
    def __init__(self, store: Metastore, lease_seconds: float = 30.0):
        self.store = store
        self.lease_seconds = lease_seconds
        store.register_ddl(DDL)
        store.register_ddl(ROUTES)
        store.ensure_columns("task_runs", TASK_COLUMNS)
        store.ensure_columns("job_runs", RUN_COLUMNS)
        store.ensure_columns("workers", WORKER_COLUMNS)
        store.register_ddl(
            "CREATE INDEX IF NOT EXISTS idx_task_runs_status ON task_runs(status);"
            "CREATE INDEX IF NOT EXISTS idx_job_runs_status ON job_runs(status);"
        )

    def submit(self, run_id: str, job: dict, trigger: str, parameters: dict, scheduled_for: str | None) -> None:
        """Store a run with a copy of the job definition (later edits of the job do not change it) and start it if
        possible.
        """
        with self.store.tx() as c:
            c.execute(
                "INSERT INTO job_runs(id, job_id, status, trigger, run_as, parameters, scheduled_for, created_at,"
                " yaml_path, yaml_sha, definition) VALUES (?,?,'PENDING',?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    job["id"],
                    trigger,
                    job["owner"],
                    json.dumps(parameters),
                    scheduled_for,
                    utcnow(),
                    job["yaml_path"],
                    job["yaml_sha"],
                    json.dumps({"tasks": job["tasks"], "timeout_seconds": job["timeout_seconds"]}),
                ),
            )
            c.executemany(
                "INSERT INTO task_runs(run_id, task_key, status, queue) VALUES (?,?,'PENDING',?)",
                [(run_id, t["task_key"], t["queue"]) for t in job["tasks"]],
            )
            self._admit(c, job["id"])

    def cancel(self, run_id: str) -> None:
        """Waiting tasks are canceled now; running ones when their worker notices (about a second)."""
        with self.store.tx() as c:
            c.execute(
                "UPDATE job_runs SET cancel_requested=1 WHERE id=? AND status IN ('PENDING','RUNNING')", (run_id,)
            )
            self._advance(c, run_id)

    def repair(self, run_id: str) -> list[str]:
        """Run the tasks of a finished run again that did not succeed. The others keep their results. Returns the task
        keys.
        """
        with self.store.tx() as c:
            run = c.execute("SELECT * FROM job_runs WHERE id=?", (run_id,)).fetchone()
            keys = [
                r["task_key"]
                for r in c.execute("SELECT task_key FROM task_runs WHERE run_id=? AND status<>'SUCCESS'", (run_id,))
            ]
            if run["status"] in RUN_ACTIVE or run["definition"] is None or not keys:
                return []
            marks = ",".join("?" * len(keys))
            c.execute(
                "UPDATE task_runs SET status='PENDING', attempt=0, lost_workers=0, started_at=NULL, ended_at=NULL,"
                f" exit_code=NULL, message=NULL, lease=NULL WHERE run_id=? AND task_key IN ({marks})",
                (run_id, *keys),
            )
            c.execute("DELETE FROM alerts WHERE run_id=?", (run_id,))
            c.execute(f"DELETE FROM data_checks WHERE run_id=? AND task_key IN ({marks})", (run_id, *keys))
            c.execute(
                "UPDATE job_runs SET status='PENDING', ended_at=NULL, message=NULL, cancel_requested=0,"
                " repairs=repairs+1 WHERE id=?",
                (run_id,),
            )
            self._admit(c, run["job_id"])
        return keys

    def _admit(self, c, job_id: str) -> None:
        """Start waiting runs of a job, oldest first, up to its max_concurrent_runs."""
        job = c.execute("SELECT max_concurrent_runs n FROM jobs WHERE id=?", (job_id,)).fetchone()
        running = c.execute(
            "SELECT COUNT(*) n FROM job_runs WHERE job_id=? AND status='RUNNING'", (job_id,)
        ).fetchone()["n"]
        free = max(0, (job["n"] if job else 0) - running)
        for r in c.execute(
            "SELECT id FROM job_runs WHERE job_id=? AND status='PENDING' ORDER BY rowid LIMIT ?", (job_id, free)
        ).fetchall():
            c.execute("UPDATE job_runs SET status='RUNNING', started_at=? WHERE id=?", (utcnow(), r["id"]))
            self._advance(c, r["id"])

    def _advance(self, c, run_id: str) -> None:
        """Queue the tasks whose dependencies are done, skip those that cannot run, and finish the run after its last
        task.
        """
        run = c.execute("SELECT * FROM job_runs WHERE id=?", (run_id,)).fetchone()
        if run is None or run["status"] not in RUN_ACTIVE:
            return
        now = utcnow()
        if run["definition"] is None:  # submitted by a version without the queue
            c.execute(
                "UPDATE task_runs SET status='FAILED', ended_at=? WHERE run_id=? AND status IN ('PENDING','RUNNING')",
                (now, run_id),
            )
            return self._finish(c, run, "FAILED", "Interrupted by an upgrade; run it again")
        if run["cancel_requested"]:
            c.execute(
                "UPDATE task_runs SET status='CANCELED', ended_at=?, message='Run canceled'"
                " WHERE run_id=? AND status IN ('PENDING','QUEUED')",
                (now, run_id),
            )
        elif run["status"] == "PENDING":
            return
        state = {
            r["task_key"]: r["status"]
            for r in c.execute("SELECT task_key, status FROM task_runs WHERE run_id=?", (run_id,))
        }
        waiting = [t for t in json.loads(run["definition"])["tasks"] if state[t["task_key"]] == "PENDING"]
        moved = True
        while moved:  # a skipped task can make the next one skippable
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
                    c.execute(
                        "UPDATE task_runs SET status='SKIPPED', ended_at=?, message='Upstream task did not succeed'"
                        " WHERE run_id=? AND task_key=?",
                        (now, run_id, key),
                    )
                else:
                    state[key] = "QUEUED"
                    c.execute(
                        "UPDATE task_runs SET status='QUEUED', queued_at=?, available_at=?"
                        " WHERE run_id=? AND task_key=?",
                        (self.store.now(), self.store.now(), run_id, key),
                    )
        final = set(state.values())
        if final & set(TASK_ACTIVE):
            return
        if "CANCELED" in final:
            self._finish(c, run, "CANCELED", None)
        else:
            self._finish(c, run, "FAILED" if final & {"FAILED", "TIMED_OUT"} else "SUCCESS", None)

    def _finish(self, c, run: dict, status: str, message: str | None) -> None:
        c.execute(
            "UPDATE job_runs SET status=?, ended_at=?, message=COALESCE(?, message) WHERE id=?",
            (status, utcnow(), message, run["id"]),
        )
        c.execute("DELETE FROM alerts WHERE run_id=?", (run["id"],))  # of the run before a repair
        if status == "FAILED":
            now = self.store.now()
            c.execute("INSERT INTO alerts(run_id, created_at, next_at) VALUES (?,?,?)", (run["id"], now, now))
        self._admit(c, run["job_id"])
