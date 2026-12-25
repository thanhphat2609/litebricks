"""The worker's side of the queue: claim a task, keep it, report the result; and take back tasks of lost workers."""

from __future__ import annotations

import json
import uuid

from ..catalog.store import utcnow
from .memory import machine
from .queue_schema import Claim
from .routes import Routes

MAX_LOST_WORKERS = 3  # a task that keeps taking its worker down must not do so for ever


class Leases(Routes):
    def claim(self, worker_id: str, host: str, queues: list[str]) -> Claim | None:
        """Take the task that has waited longest in one of these queues, or None."""
        marks = ",".join("?" * len(queues))
        find = (
            f"SELECT rowid, * FROM task_runs WHERE status='QUEUED' AND queue IN ({marks}) AND available_at<=?"
            " ORDER BY queued_at, rowid LIMIT 1"
        )
        if self.store.query_one(find, (*queues, self.store.now())) is None:  # cheap check without a write lock
            return None
        with self.store.tx() as c:
            t = c.execute(find, (*queues, self.store.now())).fetchone()
            if t is None:
                return None
            run = c.execute("SELECT * FROM job_runs WHERE id=?", (t["run_id"],)).fetchone()
            definition = json.loads(run["definition"])
            task = next(x for x in definition["tasks"] if x["task_key"] == t["task_key"])
            lease, attempt = uuid.uuid4().hex, t["attempt"] + 1
            attempts = task["max_retries"] + 1
            c.execute(
                "UPDATE task_runs SET status='RUNNING', attempt=?, started_at=?, ended_at=NULL, exit_code=NULL,"
                " message=?, lease=?, heartbeat_at=?, worker=?, host=?, wait_seconds=?, sql_memory=NULL,"
                " python_memory=NULL WHERE rowid=?",
                (
                    attempt,
                    utcnow(),
                    f"Attempt {attempt}/{attempts}" if attempts > 1 else None,
                    lease,
                    self.store.now(),
                    worker_id,
                    host,
                    max(0.0, self.store.now() - t["available_at"]),
                    t["rowid"],
                ),
            )
            self._taken(c, t, lease, attempt, worker_id, host)
        return Claim(
            lease=lease,
            task=task,
            attempt=attempt,
            timeout=task["timeout_seconds"] or definition["timeout_seconds"],
            run={
                "id": run["id"],
                "job_id": run["job_id"],
                "run_as": run["run_as"],
                "parameters": json.loads(run["parameters"] or "{}"),
            },
        )

    def complete(self, claim: Claim, status: str, exit_code: int | None, message: str | None) -> bool:
        """Report the end of an attempt. False when the lease was lost: the result is ignored."""
        with self.store.tx() as c:
            t = c.execute(
                "SELECT t.rowid, r.cancel_requested FROM task_runs t JOIN job_runs r ON r.id=t.run_id"
                " WHERE t.lease=? AND t.status='RUNNING'",
                (claim.lease,),
            ).fetchone()
            if t is None:
                return False
            self._left(c, claim.lease, status, message)
            retry = (
                status in ("FAILED", "TIMED_OUT")
                and claim.attempt <= claim.task["max_retries"]
                and not t["cancel_requested"]
            )
            if retry:
                now = self.store.now()
                c.execute(
                    "UPDATE task_runs SET status='QUEUED', queued_at=?, available_at=?, ended_at=?, exit_code=?,"
                    " message=?, lease=NULL WHERE rowid=?",
                    (
                        now,
                        now + claim.task["retry_delay_seconds"],
                        utcnow(),
                        exit_code,
                        f"Attempt {claim.attempt} failed ({message}); waiting to retry",
                        t["rowid"],
                    ),
                )
            else:
                c.execute(
                    "UPDATE task_runs SET status=?, ended_at=?, exit_code=?, message=?, lease=NULL WHERE rowid=?",
                    (status, utcnow(), exit_code, message, t["rowid"]),
                )
                self._advance(c, claim.run["id"])
        return True

    def release(self, claim: Claim) -> None:
        """Give a task back (the worker is stopping). It does not count as an attempt."""
        with self.store.tx() as c:
            c.execute(
                "UPDATE task_runs SET status='QUEUED', attempt=attempt-1, available_at=?, started_at=NULL, lease=NULL,"
                " message='Its worker stopped; waiting for another one' WHERE lease=? AND status='RUNNING'",
                (self.store.now(), claim.lease),
            )
            self._left(c, claim.lease, "RETURNED", "Its worker was stopped")
            self._advance(c, claim.run["id"])

    def heartbeat(self, leases: list[str]) -> dict[str, str]:
        """Keep leases alive. Returns the ones the worker must stop: ``{lease: "canceled" | "lost"}``."""
        if not leases:
            return {}
        marks = ",".join("?" * len(leases))
        with self.store.tx() as c:
            c.execute(
                f"UPDATE task_runs SET heartbeat_at=? WHERE status='RUNNING' AND lease IN ({marks})",
                (self.store.now(), *leases),
            )
        return self.check(leases)

    def check(self, leases: list[str]) -> dict[str, str]:
        if not leases:
            return {}
        marks = ",".join("?" * len(leases))
        rows = {
            r["lease"]: r["cancel_requested"]
            for r in self.store.query(
                "SELECT t.lease, r.cancel_requested FROM task_runs t JOIN job_runs r ON r.id=t.run_id"
                f" WHERE t.status='RUNNING' AND t.lease IN ({marks})",
                leases,
            )
        }
        return {k: "canceled" if k in rows else "lost" for k in leases if rows.get(k, 1)}

    def note_script(self, claim: Claim, path: str, sha: str | None, engines: str | None = None) -> None:
        self.store.execute(
            "UPDATE task_runs SET script_path=?, script_sha=?, engines=? WHERE lease=?",
            (path, sha, engines, claim.lease),
        )

    def note_memory(self, run_id: str, task_key: str, sql: int | None = None, python: int | None = None) -> None:
        """Keep the highest value of the attempt."""
        self.store.execute(
            "UPDATE task_runs SET sql_memory=CASE WHEN ? > COALESCE(sql_memory,0) THEN ? ELSE sql_memory END,"
            " python_memory=CASE WHEN ? > COALESCE(python_memory,0) THEN ? ELSE python_memory END"
            " WHERE run_id=? AND task_key=?",
            (sql or 0, sql, python or 0, python, run_id, task_key),
        )

    def note_check(self, run_id: str, task_key: str, name: str, bad_rows: int) -> None:
        self.store.execute(
            "INSERT INTO data_checks(run_id, task_key, name, bad_rows, checked_at) VALUES (?,?,?,?,?)"
            " ON CONFLICT(run_id, task_key, name) DO UPDATE SET bad_rows=excluded.bad_rows,"
            " checked_at=excluded.checked_at",
            (run_id, task_key, name, bad_rows, utcnow()),
        )

    def register_worker(self, worker_id: str, host: str, queues: list[str], concurrency: int) -> None:
        with self.store.tx() as c:
            c.execute("DELETE FROM workers WHERE id=?", (worker_id,))
            c.execute(
                "INSERT INTO workers(id, host, queues, concurrency, started_at, heartbeat_at) VALUES (?,?,?,?,?,?)",
                (worker_id, host, ",".join(queues), concurrency, utcnow(), self.store.now()),
            )
        self.worker_alive(worker_id)

    def worker_alive(self, worker_id: str) -> None:
        m = machine()
        self.store.execute(
            "UPDATE workers SET heartbeat_at=?, cpus=?, memory_total=?, memory_available=? WHERE id=?",
            (self.store.now(), m["cpus"], m["memory_total"], m["memory_available"], worker_id),
        )

    def unregister_worker(self, worker_id: str) -> None:
        self.store.execute("DELETE FROM workers WHERE id=?", (worker_id,))

    def maintain(self) -> int:
        """Requeue tasks of dead workers and forget those workers. Safe to call from any process. Returns tasks taken
        back.
        """
        if self.store.settling(self.lease_seconds):
            return 0
        limit = self.store.now() - self.lease_seconds
        stale = "status='RUNNING' AND (heartbeat_at IS NULL OR heartbeat_at < ?)"
        old = "SELECT id FROM job_runs WHERE definition IS NULL AND status IN ('PENDING','RUNNING')"
        if (
            not self.store.query_one(f"SELECT 1 FROM task_runs WHERE {stale}", (limit,))
            and not self.store.query_one("SELECT 1 FROM workers WHERE heartbeat_at < ?", (limit,))
            and not self.store.query_one(old)
        ):
            return 0
        with self.store.tx() as c:
            for r in c.execute(old).fetchall():
                self._advance(c, r["id"])
            c.execute("DELETE FROM workers WHERE heartbeat_at < ?", (limit,))
            rows = c.execute(
                f"SELECT rowid, run_id, lost_workers, lease FROM task_runs WHERE {stale}", (limit,)
            ).fetchall()
            for t in rows:
                lost = t["lost_workers"] + 1
                self._left(c, t["lease"], "LOST", "Its worker stopped answering")
                if lost >= MAX_LOST_WORKERS:
                    c.execute(
                        "UPDATE task_runs SET status='FAILED', ended_at=?, lease=NULL, lost_workers=?, message=?"
                        " WHERE rowid=?",
                        (utcnow(), lost, f"Its worker died {lost} times while running it (out of memory?)", t["rowid"]),
                    )
                else:
                    c.execute(
                        "UPDATE task_runs SET status='QUEUED', "
                        " attempt=CASE WHEN attempt>0 THEN attempt-1 ELSE 0 END, available_at=?, lease=NULL,"
                        " started_at=NULL, lost_workers=?, message='Its worker died; waiting for another one'"
                        " WHERE rowid=?",
                        (self.store.now(), lost, t["rowid"]),
                    )
                self._advance(c, t["run_id"])
        return len(rows)
