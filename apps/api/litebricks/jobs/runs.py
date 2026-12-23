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
_RUNS = "SELECT r.*, j.name AS job_name FROM job_runs r JOIN jobs j ON j.id = r.job_id"
_TASK_FIELDS = (
    *("task_key", "status", "attempt", "started_at", "ended_at", "exit_code", "message", "script_path", "script_sha"),
    *("host", "worker", "queue", "engines", "wait_seconds", "sql_memory", "python_memory"),
)


def _head(row) -> dict:
    """A run without its tasks."""
    d = {k: v for k, v in dict(row).items() if k not in ("rowid", "definition")}
    d["cancel_requested"] = bool(d["cancel_requested"])
    d["parameters"] = _loads(d["parameters"], {})
    return d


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
        found = self._runs([rid])
        if not found:
            raise NotFound(f"Run '{rid}' does not exist")
        return found[0]

    def _runs(self, ids: list[str]) -> list[dict]:
        """These runs with their tasks, in the order of ``ids``."""
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        checks: dict[tuple, list[dict]] = {}
        for r in self.store.query(
            f"SELECT run_id, task_key, name, bad_rows FROM data_checks WHERE run_id IN ({marks})"
            " ORDER BY checked_at, name",
            ids,
        ):
            checks.setdefault((r["run_id"], r["task_key"]), []).append({"name": r["name"], "bad_rows": r["bad_rows"]})
        tasks: dict[str, list[dict]] = {}
        for t in self.store.query(f"SELECT * FROM task_runs WHERE run_id IN ({marks})", ids):
            task = {k: t[k] for k in _TASK_FIELDS} | {"checks": checks.get((t["run_id"], t["task_key"]), [])}
            tasks.setdefault(t["run_id"], []).append(task)
        runs = {}
        for row in self.store.query(f"{_RUNS} WHERE r.id IN ({marks})", ids):
            d = _head(row)
            d["definition"] = _loads(row["definition"], {"tasks": []})["tasks"]  # the graph when the run started
            order = {t["task_key"]: i for i, t in enumerate(d["definition"])}
            d["tasks"] = sorted(tasks.get(d["id"], []), key=lambda t: order.get(t["task_key"], 0))
            runs[d["id"]] = d
        return [runs[i] for i in ids if i in runs]

    def get_run(self, p: Principal, rid: str) -> dict:
        run = self._run(rid)
        self._manageable(p, run["job_id"])
        return run

    def list_runs(self, p: Principal, jid: str | None = None, limit: int = 50) -> list[dict]:
        """The newest runs that this person may see, without their tasks: pages ask for this list again and again."""
        limit = max(1, min(int(limit), 500))
        if jid:
            self._manageable(p, jid)
            where, values = "WHERE r.job_id=?", (jid,)
        else:
            where, values = self._mine(p)
        return [
            _head(r) for r in self.store.query(f"{_RUNS} {where} ORDER BY r.created_at DESC LIMIT ?", (*values, limit))
        ]

    def count_active(self, p: Principal) -> int:
        where, values = self._mine(p)
        return self.store.query_one(
            f"SELECT COUNT(*) n FROM job_runs r JOIN jobs j ON j.id=r.job_id {where or 'WHERE 1=1'}"
            " AND r.status IN ('PENDING','RUNNING')",
            values,
        )["n"]

    @staticmethod
    def _mine(p: Principal) -> tuple[str, tuple]:
        if p.is_admin:
            return "", ()
        return f"WHERE j.owner IN ({','.join('?' * len(p.names))})", tuple(p.names)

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
        rows: dict[tuple, list] = {}
        for r in self.store.query(
            "SELECT run_id, task_key, cell, source, target FROM lineage"
            f" WHERE run_id IN ({','.join('?' * len(ids)) or 'NULL'}) ORDER BY id",
            ids,
        ):
            rows.setdefault((r["run_id"], r["task_key"]), []).append(r)
        out = []
        for run in self._runs(ids):
            for t in run["tasks"]:
                mine = rows.get((run["id"], t["task_key"]), [])
                t["reads"] = sorted({r["source"] for r in mine if r["source"]})
                t["writes"] = sorted({r["target"] for r in mine if r["target"] is not None})
                t["cells"] = self._cells(mine)
            run.pop("parameters", None)
            run.pop("definition", None)
            out.append(run)
        return out

    @staticmethod
    def _cells(rows: list) -> list[dict]:
        """What each cell of a notebook task read and wrote."""
        cells: dict[str, dict] = {}
        for r in rows:
            if r["cell"] is None:
                continue
            c = cells.setdefault(r["cell"], {"cell": r["cell"], "reads": [], "writes": []})
            for side, name in (("reads", r["source"]), ("writes", r["target"])):
                if name and name not in c[side]:
                    c[side].append(name)
        return list(cells.values())
