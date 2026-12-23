"""Start, stop, repair and look at runs: state, logs, notebook outputs and lineage."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from ..catalog.models import Principal
from ..catalog.store import INTEGRITY
from ..errors import BadRequest, Conflict, NotFound, PermissionDenied
from . import logs
from .checks import _KEY_RE
from .definitions import _loads
from .queue_schema import RUN_ACTIVE

MAX_WAITING_RUNS = 200  # per job


class JobRuns:
    def run_now(
        self,
        p: Principal,
        jid: str,
        parameters: dict | None = None,
        *,
        trigger: str = "MANUAL",
        scheduled_for: str | None = None,
    ) -> dict:
        job = self._manageable(p, jid) if trigger == "MANUAL" else self._job(jid)
        if self._closed:
            raise Conflict("Server is shutting down")
        self._validate_parameters(parameters)
        for t in job["tasks"]:  # fail fast if a file disappeared
            self.check_script(t["file_path"], must_exist=True, owner=job["owner"])
        waiting = self.store.query_one("SELECT COUNT(*) n FROM job_runs WHERE job_id=? AND status='PENDING'", (jid,))[
            "n"
        ]
        if waiting >= MAX_WAITING_RUNS:
            raise Conflict(f"Job already has {waiting} runs waiting to start")
        rid = uuid.uuid4().hex[:16]
        # the day of the run in the job's time zone; a caller may give another day to load old data again
        at = datetime.fromisoformat(scheduled_for) if scheduled_for else datetime.now(UTC)
        run_date = at.astimezone(ZoneInfo(job["schedule"]["timezone"] if job["schedule"] else "UTC")).date().isoformat()
        values = {"run_date": run_date, **job["parameters"], **(parameters or {})}
        try:
            self.queue.submit(rid, job, trigger, values, scheduled_for)
        except INTEGRITY:
            raise Conflict("This scheduled run was already created") from None
        self._wake_workers()
        self.store.audit(p.name, "RUN_JOB", jid, detail={"run_id": rid, "trigger": trigger})
        return self.get_run(p, rid) if trigger == "MANUAL" else self._run(rid)

    def _wake_workers(self) -> None:
        self.ensure_workers()
        if self.worker:
            self.worker.wake()

    def repair_run(self, p: Principal, rid: str) -> dict:
        """Run only the failed, canceled and skipped tasks of a finished run again, with the same parameters."""
        run = self.get_run(p, rid)
        if self._closed:
            raise Conflict("Server is shutting down")
        if run["status"] in RUN_ACTIVE:
            raise Conflict("The run is still active; repair it when it has ended")
        for t in run["tasks"]:
            if t["status"] != "SUCCESS":
                self.check_script(self._task(run, t["task_key"])["file_path"], must_exist=True, owner=run["run_as"])
        keys = self.queue.repair(rid)
        if not keys:
            raise Conflict("Nothing to repair: every task succeeded")
        self._wake_workers()
        self.store.audit(p.name, "REPAIR_RUN", rid, detail={"tasks": keys})
        return self._run(rid)

    @staticmethod
    def _task(run: dict, key: str) -> dict:
        return next(t for t in run["definition"] if t["task_key"] == key)

    def _run(self, rid: str) -> dict:
        row = self.store.query_one(
            "SELECT r.*, j.name AS job_name FROM job_runs r JOIN jobs j ON j.id = r.job_id WHERE r.id=?", (rid,)
        )
        if row is None:
            raise NotFound(f"Run '{rid}' does not exist")
        tasks = self.store.query("SELECT * FROM task_runs WHERE run_id=?", (rid,))
        d = dict(row)
        d.pop("rowid", None)
        definition = _loads(d.pop("definition"), {"tasks": []})
        order = {t["task_key"]: i for i, t in enumerate(definition["tasks"])}
        d["cancel_requested"] = bool(d["cancel_requested"])
        d["parameters"] = _loads(d["parameters"], {})
        d["definition"] = definition["tasks"]  # the graph as it was when the run started
        checks: dict[str, list[dict]] = {}
        for r in self.store.query(
            "SELECT task_key, name, bad_rows FROM data_checks WHERE run_id=? ORDER BY checked_at, name", (rid,)
        ):
            checks.setdefault(r["task_key"], []).append({"name": r["name"], "bad_rows": r["bad_rows"]})
        d["tasks"] = sorted(
            (
                {
                    k: t[k]
                    for k in (
                        "task_key",
                        "status",
                        "attempt",
                        "started_at",
                        "ended_at",
                        "exit_code",
                        "message",
                        "script_path",
                        "script_sha",
                        "host",
                        "worker",
                        "queue",
                        "engines",
                        "wait_seconds",
                        "sql_memory",
                        "python_memory",
                    )
                }
                | {"checks": checks.get(t["task_key"], [])}
                for t in tasks
            ),
            key=lambda t: order.get(t["task_key"], 0),
        )
        return d

    def get_run(self, p: Principal, rid: str) -> dict:
        run = self._run(rid)
        self._manageable(p, run["job_id"])
        return run

    def list_runs(self, p: Principal, jid: str | None = None, limit: int = 50) -> list[dict]:
        limit = max(1, min(int(limit), 500))
        if jid:
            self._manageable(p, jid)
            rows = self.store.query(
                "SELECT id FROM job_runs WHERE job_id=? ORDER BY created_at DESC LIMIT ?", (jid, limit)
            )
        else:
            rows = self.store.query("SELECT id FROM job_runs ORDER BY created_at DESC LIMIT ?", (limit * 4,))
        out = []
        for r in rows:
            run = self._run(r["id"])
            if p.is_admin or self._job_owner(run["job_id"]) in p.names:
                out.append(run)
        return out[:limit]

    def _job_owner(self, jid: str) -> str | None:
        row = self.store.query_one("SELECT owner FROM jobs WHERE id=?", (jid,))
        return row["owner"] if row else None

    def cancel_run(self, p: Principal, rid: str) -> dict:
        run = self.get_run(p, rid)
        if run["status"] not in RUN_ACTIVE:
            raise Conflict(f"Run is already {run['status']}")
        self.queue.cancel(rid)
        self.store.audit(p.name, "CANCEL_RUN", rid)
        return self._run(rid)

    def forget_run(self, rid: str, before: str) -> bool:
        """Remove an old run and its logs; only the clean-up calls this, after an admin said yes. A run that was
        repaired in the meantime stays.
        """
        gone = self.store.execute(
            "DELETE FROM job_runs WHERE id=? AND status NOT IN ('PENDING','RUNNING') AND ended_at<?", (rid, before)
        )
        if gone:
            logs.remove(self.settings, rid)
        return bool(gone)

    def wait(self, rid: str, timeout: float = 60.0) -> dict:
        """Block until a run is no longer active (tests, SDK, CLI)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            run = self._run(rid)
            if run["status"] not in RUN_ACTIVE:
                return run
            time.sleep(0.1)
        raise TimeoutError(f"Run {rid} still active after {timeout}s")

    def get_task_log(self, p: Principal, rid: str, task_key: str, offset: int = 0) -> dict:
        self.get_run(p, rid)
        if not _KEY_RE.match(task_key):
            raise BadRequest("Invalid task_key")
        return logs.read(self.settings, rid, task_key, offset)

    def run_lineage(self, p: Principal, limit: int = 50, job_id: str | None = None) -> list[dict]:
        """Recent runs with, per task: node, script version, and the tables / connections it read and wrote."""
        if not p.is_admin:
            raise PermissionDenied("Only admins can view run lineage")
        limit = max(1, min(int(limit), 500))
        if job_id:
            ids = [
                r["id"]
                for r in self.store.query(
                    "SELECT id FROM job_runs WHERE job_id=? ORDER BY created_at DESC LIMIT ?", (job_id, limit)
                )
            ]
        else:
            ids = [
                r["id"] for r in self.store.query("SELECT id FROM job_runs ORDER BY created_at DESC LIMIT ?", (limit,))
            ]
        out = []
        for rid in ids:
            run = self._run(rid)
            for t in run["tasks"]:
                t["reads"] = [
                    r["source"]
                    for r in self.store.query(
                        "SELECT DISTINCT source FROM lineage WHERE run_id=? AND task_key=? AND source != ''"
                        " ORDER BY source",
                        (rid, t["task_key"]),
                    )
                ]
                t["writes"] = [
                    r["target"]
                    for r in self.store.query(
                        "SELECT DISTINCT target FROM lineage WHERE run_id=? AND task_key=? ORDER BY target",
                        (rid, t["task_key"]),
                    )
                ]
                t["cells"] = self._cells(rid, t["task_key"])
            run.pop("parameters", None)
            run.pop("definition", None)
            out.append(run)
        return out

    def _cells(self, rid: str, key: str) -> list[dict]:
        """What each cell of a notebook task read and wrote."""
        cells: dict[str, dict] = {}
        for r in self.store.query(
            "SELECT cell, source, target FROM lineage WHERE run_id=? AND task_key=? AND cell IS NOT NULL ORDER BY id",
            (rid, key),
        ):
            c = cells.setdefault(r["cell"], {"cell": r["cell"], "reads": [], "writes": []})
            for side, name in (("reads", r["source"]), ("writes", r["target"])):
                if name and name not in c[side]:
                    c[side].append(name)
        return list(cells.values())
