"""Jobs: run Python files from the workspace as tasks, with a DAG, retries, timeouts, cancel and cron.

Execution model
---------------
* A *job* is a list of *tasks*; each task is one ``.py`` file under the workspace directory.
* ``run_now`` (or the scheduler) submits a *run* to the queue (``queue.py``); workers (``worker.py``) execute it: tasks
  whose dependencies succeeded run in parallel, a failed task makes its dependants ``SKIPPED``.
* Every task attempt is a separate OS subprocess (the worker's interpreter) with stdout/stderr appended
  to ``runs/<run_id>/<task_key>.log``. Run context reaches the script through ``LITEBRICKS_*`` env vars
  and the ``litebricks`` SDK.
* Jobs run *as the job owner*: the SDK enforces that principal's catalog privileges. A subprocess is not a
  security sandbox, though; see PLAN.md section 7.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from croniter import croniter

from ..catalog.models import Principal
from ..catalog.store import utcnow
from ..config import is_within
from ..errors import BadRequest, Conflict, NotFound, PermissionDenied
from .pipeline import dump_pipeline, parse_pipeline
from .pipeline import sha as pipeline_sha
from .queue import RUN_ACTIVE, TaskQueue
from .worker import Worker

if TYPE_CHECKING:
    from ..notebooks.host import NotebookHost
    from ..runtime import Runtime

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

log = logging.getLogger("litebricks.jobs")
MAX_WAITING_RUNS = 200          # per job
_KEY_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
SCHEDULE_GRACE_SECONDS = 120
MAX_LOG_CHUNK = 1_000_000


def _loads(s: str | None, default):
    return json.loads(s) if s else default


class JobService:
    def __init__(self, rt: "Runtime"):
        self.rt = rt
        self.store = rt.store
        self.settings = rt.settings
        self.store.register_ddl(DDL)
        self.store.ensure_columns("jobs", {"yaml_path": "TEXT", "yaml_sha": "TEXT", "parameters": "TEXT"})
        self.store.ensure_columns("job_runs", {"yaml_path": "TEXT", "yaml_sha": "TEXT"})
        self.store.ensure_columns("job_tasks", {"queue": "TEXT"})
        self.store.ensure_columns("task_runs", {"script_path": "TEXT", "script_sha": "TEXT", "host": "TEXT",
                                                "worker": "TEXT"})
        self.store.register_ddl("CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_yaml ON jobs(yaml_path)"
                                " WHERE yaml_path IS NOT NULL;")
        self.queue = TaskQueue(self.store, self.settings.lease_seconds)
        self.worker: Worker | None = None       # the workers inside this process, if any
        self.notebook_host: "NotebookHost | None" = None
        self._lock = threading.Lock()
        self._upkeep: threading.Thread | None = None
        self._stop = threading.Event()
        self._closed = False

    # ================================================================== lifecycle
    def start(self, scheduler: bool = True, tick_seconds: float = 10.0) -> None:
        """Server start: take back tasks of dead workers, fire cron schedules, and run tasks here unless workers are separate."""
        if self._upkeep is None:
            self._stop.clear()
            self._upkeep = threading.Thread(
                target=self._upkeep_loop, args=(tick_seconds, scheduler), name="lb-upkeep", daemon=True)
            self._upkeep.start()
        self.ensure_workers()

    def ensure_workers(self) -> None:
        from ..notebooks.host import NotebookHost
        if self.settings.execution != "local":
            return
        with self._lock:
            if self.worker is None and not self._closed:
                self.worker = Worker(self.rt, list(self.settings.queues), self.settings.max_parallel_tasks)
                self.worker.start()
                self.notebook_host = NotebookHost(self.rt, self.settings.max_notebooks)
                self.notebook_host.start()

    def shutdown(self) -> None:
        """Tasks running in this process go back to the queue and continue after the next start."""
        with self._lock:
            self._closed = True
        self._stop.set()
        if self.worker:
            self.worker.stop()
            self.notebook_host.stop()
        if self._upkeep:
            self._upkeep.join(timeout=5)
            self._upkeep = None

    # ================================================================== validation
    def _norm_task(self, raw: dict, position: int, owner: str) -> dict:
        key = str(raw.get("task_key", "")).strip()
        if not _KEY_RE.match(key):
            raise BadRequest(f"Invalid task_key '{key}': use letters, digits, '_' or '-' (max 64)")
        path = self.check_script(str(raw.get("file_path", "")), must_exist=True, owner=owner)
        params = raw.get("parameters") or {}
        deps = raw.get("depends_on") or []
        if not isinstance(params, dict):
            raise BadRequest(f"Task '{key}': parameters must be an object")
        if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps):
            raise BadRequest(f"Task '{key}': depends_on must be a list of task keys")
        retries = int(raw.get("max_retries") or 0)
        delay = int(raw.get("retry_delay_seconds") or 0)
        timeout = raw.get("timeout_seconds")
        if not 0 <= retries <= 10 or delay < 0:
            raise BadRequest(f"Task '{key}': max_retries must be 0-10 and retry_delay_seconds >= 0")
        if timeout is not None and int(timeout) <= 0:
            raise BadRequest(f"Task '{key}': timeout_seconds must be positive")
        queue = str(raw.get("queue") or self.settings.default_queue)
        if queue not in self.settings.queues:
            raise BadRequest(f"Task '{key}': unknown queue '{queue}'; choose one of {', '.join(self.settings.queues)}")
        return {"task_key": key, "file_path": path, "parameters": params, "depends_on": list(dict.fromkeys(deps)),
                "max_retries": retries, "retry_delay_seconds": delay,
                "timeout_seconds": int(timeout) if timeout is not None else None, "position": position, "queue": queue}

    def _check_owner_path(self, owner: str, rel: str) -> None:
        """Scripts run with the owner's privileges, so only the owner may be able to edit them.

        Users/<x>/... may only be run by x; anything else only by admins (who alone can write there).
        """
        parts = rel.split("/")
        if len(parts) >= 3 and parts[0] == "Users":
            if parts[1] != owner:
                raise PermissionDenied(f"A job owned by '{owner}' cannot run files from 'Users/{parts[1]}/'")
        elif not self.rt.catalog.get_principal(owner).is_admin:
            raise PermissionDenied(f"Jobs owned by '{owner}' can only run files from 'Users/{owner}/'")

    def check_script(self, file_path: str, must_exist: bool, owner: str) -> str:
        rel = file_path.replace("\\", "/").strip().lstrip("/")
        if not rel or not rel.lower().endswith(".py"):
            raise BadRequest(f"Task file must be a .py file in the workspace (got '{file_path}')")
        if any(seg == ".." for seg in rel.split("/")):
            raise PermissionDenied(f"Task file '{file_path}' is outside the workspace")
        self._check_owner_path(owner, rel)
        if must_exist and not self.rt.workspace.fs.is_file(rel):
            raise BadRequest(f"Task file '{rel}' does not exist in the workspace")
        return rel

    @staticmethod
    def _validate_dag(tasks: list[dict]) -> None:
        keys = [t["task_key"] for t in tasks]
        if not keys:
            raise BadRequest("A job needs at least one task")
        if len(set(keys)) != len(keys):
            raise BadRequest("Duplicate task_key")
        for t in tasks:
            for d in t["depends_on"]:
                if d not in keys:
                    raise BadRequest(f"Task '{t['task_key']}' depends on unknown task '{d}'")
                if d == t["task_key"]:
                    raise BadRequest(f"Task '{d}' cannot depend on itself")
        indeg = {t["task_key"]: len(t["depends_on"]) for t in tasks}
        children: dict[str, list[str]] = {k: [] for k in keys}
        for t in tasks:
            for d in t["depends_on"]:
                children[d].append(t["task_key"])
        ready, seen = [k for k, n in indeg.items() if n == 0], 0
        while ready:
            k = ready.pop()
            seen += 1
            for c in children[k]:
                indeg[c] -= 1
                if indeg[c] == 0:
                    ready.append(c)
        if seen != len(keys):
            raise BadRequest("Task dependencies contain a cycle")

    @staticmethod
    def _validate_parameters(parameters: dict | None) -> None:
        if parameters is not None and not isinstance(parameters, dict):
            raise BadRequest("parameters must be an object")
        for name in parameters or {}:
            if not re.fullmatch(r"[A-Za-z_]\w{0,63}", str(name)):
                raise BadRequest(f"Invalid parameter name '{name}': use letters, digits and '_', starting with a letter")

    @staticmethod
    def _validate_schedule(cron: str | None, tz: str) -> None:
        if cron is None:
            return
        if not croniter.is_valid(cron) or len(cron.split()) != 5:
            raise BadRequest(f"Invalid cron expression '{cron}' (use 5 fields: min hour day month weekday)")
        try:
            ZoneInfo(tz)
        except Exception:
            raise BadRequest(f"Unknown timezone '{tz}'") from None

    # ================================================================== job CRUD
    def create_job(self, p: Principal, name: str, tasks: list[dict], description: str | None = None,
                   cron: str | None = None, timezone_name: str = "UTC", schedule_paused: bool = False,
                   max_concurrent_runs: int = 1, timeout_seconds: int | None = None,
                   yaml_path: str | None = None, yaml_sha: str | None = None, parameters: dict | None = None) -> dict:
        name = (name or "").strip()
        if not name or len(name) > 200:
            raise BadRequest("Job name is required (max 200 chars)")
        norm = [self._norm_task(t, i, p.name) for i, t in enumerate(tasks or [])]
        self._validate_dag(norm)
        self._validate_schedule(cron, timezone_name)
        if not 1 <= int(max_concurrent_runs) <= 50:
            raise BadRequest("max_concurrent_runs must be between 1 and 50")
        self._validate_parameters(parameters)
        jid, now = uuid.uuid4().hex[:12], utcnow()
        with self.store.tx() as c:
            c.execute("INSERT INTO jobs(id, name, description, owner, cron, timezone, schedule_paused,"
                      " max_concurrent_runs, timeout_seconds, created_at, updated_at, yaml_path, yaml_sha, parameters)"
                      " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (jid, name, description, p.name, cron, timezone_name, int(schedule_paused),
                       int(max_concurrent_runs), timeout_seconds, now, now, yaml_path, yaml_sha, json.dumps(parameters or {})))
            self._insert_tasks(c, jid, norm)
        self.store.audit(p.name, "CREATE_JOB", jid, detail={"name": name})
        return self._job(jid)

    def _insert_tasks(self, c, jid: str, tasks: list[dict]) -> None:
        c.executemany(
            "INSERT INTO job_tasks(job_id, task_key, file_path, parameters, depends_on, max_retries,"
            " retry_delay_seconds, timeout_seconds, position, queue) VALUES (?,?,?,?,?,?,?,?,?,?)",
            [(jid, t["task_key"], t["file_path"], json.dumps(t["parameters"]), json.dumps(t["depends_on"]),
              t["max_retries"], t["retry_delay_seconds"], t["timeout_seconds"], t["position"], t["queue"]) for t in tasks])

    @staticmethod
    def _next_run(row) -> str | None:
        """When the schedule fires next (UTC); None without a schedule or while it is paused."""
        if not row["cron"] or row["schedule_paused"]:
            return None
        now = datetime.now(ZoneInfo(row["timezone"]))
        return croniter(row["cron"], now).get_next(datetime).astimezone(timezone.utc).isoformat(timespec="seconds")

    def _job(self, jid: str) -> dict:
        row = self.store.query_one("SELECT * FROM jobs WHERE id=?", (jid,))
        if row is None:
            raise NotFound(f"Job '{jid}' does not exist")
        tasks = self.store.query("SELECT * FROM job_tasks WHERE job_id=? ORDER BY position", (jid,))
        return {
            "id": row["id"], "name": row["name"], "description": row["description"], "owner": row["owner"],
            "schedule": ({"cron": row["cron"], "timezone": row["timezone"], "paused": bool(row["schedule_paused"])}
                         if row["cron"] else None),
            "next_run_at": self._next_run(row),
            "max_concurrent_runs": row["max_concurrent_runs"], "timeout_seconds": row["timeout_seconds"],
            "created_at": row["created_at"], "updated_at": row["updated_at"],
            "yaml_path": row["yaml_path"], "yaml_sha": row["yaml_sha"], "parameters": _loads(row["parameters"], {}),
            "tasks": [{"task_key": t["task_key"], "file_path": t["file_path"],
                       "parameters": _loads(t["parameters"], {}), "depends_on": _loads(t["depends_on"], []),
                       "max_retries": t["max_retries"], "retry_delay_seconds": t["retry_delay_seconds"],
                       "timeout_seconds": t["timeout_seconds"],
                       "queue": t["queue"] or self.settings.default_queue} for t in tasks],
        }

    def _manageable(self, p: Principal, jid: str) -> dict:
        job = self._job(jid)
        if not (p.is_admin or job["owner"] in p.names):
            raise PermissionDenied(f"User '{p.name}' cannot access job '{jid}'")
        return job

    def get_job(self, p: Principal, jid: str) -> dict:
        return self._manageable(p, jid)

    def list_jobs(self, p: Principal) -> list[dict]:
        rows = self.store.query("SELECT id FROM jobs ORDER BY created_at DESC")
        out = []
        for r in rows:
            job = self._job(r["id"])
            if p.is_admin or job["owner"] in p.names:
                last = self.store.query_one(
                    "SELECT id, status, started_at, ended_at FROM job_runs WHERE job_id=? ORDER BY created_at DESC LIMIT 1",
                    (job["id"],))
                job["last_run"] = dict(last) if last else None
                out.append(job)
        return out

    def update_job(self, p: Principal, jid: str, **fields) -> dict:
        job = self._manageable(p, jid)
        yaml_meta = fields.pop("_yaml", None)       # (path, sha) when called by sync_yaml
        if job["yaml_path"] and yaml_meta is None:
            raise Conflict(f"This job is defined by the YAML file '{job['yaml_path']}'. Edit that file and sync it "
                           "(the YAML is the source of truth); delete the job to manage it by hand instead")
        name = fields.get("name", job["name"])
        sched = job["schedule"] or {}
        cron = fields["cron"] if "cron" in fields else sched.get("cron")
        tz = fields.get("timezone_name") or sched.get("timezone") or "UTC"
        paused = fields["schedule_paused"] if "schedule_paused" in fields else sched.get("paused", False)
        self._validate_schedule(cron, tz)
        tasks = None
        if fields.get("tasks") is not None:
            tasks = [self._norm_task(t, i, job["owner"]) for i, t in enumerate(fields["tasks"])]
            self._validate_dag(tasks)
        mcr = int(fields.get("max_concurrent_runs", job["max_concurrent_runs"]))
        if not 1 <= mcr <= 50:
            raise BadRequest("max_concurrent_runs must be between 1 and 50")
        parameters = fields.get("parameters", job["parameters"]) or {}
        self._validate_parameters(parameters)
        with self.store.tx() as c:
            c.execute("UPDATE jobs SET name=?, description=?, cron=?, timezone=?, schedule_paused=?,"
                      " max_concurrent_runs=?, timeout_seconds=?, updated_at=?, parameters=? WHERE id=?",
                      (name, fields.get("description", job["description"]), cron, tz, int(bool(paused)), mcr,
                       fields.get("timeout_seconds", job["timeout_seconds"]), utcnow(), json.dumps(parameters), jid))
            if tasks is not None:
                c.execute("DELETE FROM job_tasks WHERE job_id=?", (jid,))
                self._insert_tasks(c, jid, tasks)
            if yaml_meta:
                c.execute("UPDATE jobs SET yaml_path=?, yaml_sha=? WHERE id=?", (*yaml_meta, jid))
        self.store.audit(p.name, "UPDATE_JOB", jid)
        return self._job(jid)

    # ================================================================== YAML pipelines
    def validate_yaml(self, text: str) -> dict:
        """Parse a pipeline YAML (no side effects). Returns the normalised definition or raises BadRequest."""
        return parse_pipeline(text)

    def sync_yaml(self, p: Principal, path: str) -> dict:
        """Create or update the job defined by the YAML file at ``path`` (one job per YAML file)."""
        if not path or not path.lower().endswith((".yaml", ".yml")):
            raise BadRequest("A pipeline file must end in .yaml or .yml")
        f = self.rt.workspace.read(p, path)             # also checks that the caller may read this path
        spec = parse_pipeline(f["content"])
        rel, version = f["path"], pipeline_sha(f["content"])
        row = self.store.query_one("SELECT id FROM jobs WHERE yaml_path=?", (rel,))
        fields = {k: v for k, v in spec.items()}
        if row:
            job = self.update_job(p, row["id"], _yaml=(rel, version), **fields)
            created = False
        else:
            tasks = fields.pop("tasks")
            job = self.create_job(p, fields.pop("name"), tasks, yaml_path=rel, yaml_sha=version, **fields)
            created = True
        self.store.audit(p.name, "SYNC_YAML", job["id"], detail={"path": rel, "sha": version, "created": created})
        return {"created": created, "job": job}

    def export_yaml(self, p: Principal, jid: str) -> str:
        return dump_pipeline(self._manageable(p, jid))

    def delete_job(self, p: Principal, jid: str) -> None:
        self._manageable(p, jid)
        if self.store.query_one("SELECT 1 FROM job_runs WHERE job_id=? AND status IN ('PENDING','RUNNING')", (jid,)):
            raise Conflict("Job has active runs; cancel them first")
        run_ids = [r["id"] for r in self.store.query("SELECT id FROM job_runs WHERE job_id=?", (jid,))]
        self.store.execute("DELETE FROM jobs WHERE id=?", (jid,))
        for rid in run_ids:
            _rmtree(self.settings.runs_dir / rid, self.settings.runs_dir)
            if self.settings.storage.remote:
                self.settings.storage.fs("runs").rmtree(rid)
        self.store.audit(p.name, "DELETE_JOB", jid)

    # ================================================================== runs
    def run_now(self, p: Principal, jid: str, parameters: dict | None = None, *,
                trigger: str = "MANUAL", scheduled_for: str | None = None) -> dict:
        job = self._manageable(p, jid) if trigger == "MANUAL" else self._job(jid)
        if self._closed:
            raise Conflict("Server is shutting down")
        self._validate_parameters(parameters)
        for t in job["tasks"]:  # fail fast if a file disappeared
            self.check_script(t["file_path"], must_exist=True, owner=job["owner"])
        waiting = self.store.query_one("SELECT COUNT(*) n FROM job_runs WHERE job_id=? AND status='PENDING'", (jid,))["n"]
        if waiting >= MAX_WAITING_RUNS:
            raise Conflict(f"Job already has {waiting} runs waiting to start")
        rid = uuid.uuid4().hex[:16]
        # the day of the run in the job's time zone; a caller may give another day to load old data again
        at = datetime.fromisoformat(scheduled_for) if scheduled_for else datetime.now(timezone.utc)
        run_date = at.astimezone(ZoneInfo(job["schedule"]["timezone"] if job["schedule"] else "UTC")).date().isoformat()
        values = {"run_date": run_date, **job["parameters"], **(parameters or {})}
        try:
            self.queue.submit(rid, job, trigger, values, scheduled_for)
        except Exception as e:
            if "UNIQUE" in str(e):
                raise Conflict("This scheduled run was already created") from None
            raise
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
            "SELECT r.*, j.name AS job_name FROM job_runs r JOIN jobs j ON j.id = r.job_id WHERE r.id=?", (rid,))
        if row is None:
            raise NotFound(f"Run '{rid}' does not exist")
        tasks = self.store.query("SELECT * FROM task_runs WHERE run_id=?", (rid,))
        d = dict(row)
        definition = _loads(d.pop("definition"), {"tasks": []})
        order = {t["task_key"]: i for i, t in enumerate(definition["tasks"])}
        d["cancel_requested"] = bool(d["cancel_requested"])
        d["parameters"] = _loads(d["parameters"], {})
        d["definition"] = definition["tasks"]           # the graph as it was when the run started
        checks: dict[str, list[dict]] = {}
        for r in self.store.query("SELECT task_key, name, bad_rows FROM data_checks WHERE run_id=? ORDER BY checked_at, name", (rid,)):
            checks.setdefault(r["task_key"], []).append({"name": r["name"], "bad_rows": r["bad_rows"]})
        d["tasks"] = sorted(({k: t[k] for k in ("task_key", "status", "attempt", "started_at", "ended_at",
                                                 "exit_code", "message", "script_path", "script_sha", "host",
                                                 "worker", "queue", "engines")}
                            | {"checks": checks.get(t["task_key"], [])} for t in tasks),
                            key=lambda t: order.get(t["task_key"], 0))
        return d

    def get_run(self, p: Principal, rid: str) -> dict:
        run = self._run(rid)
        self._manageable(p, run["job_id"])
        return run

    def list_runs(self, p: Principal, jid: str | None = None, limit: int = 50) -> list[dict]:
        limit = max(1, min(int(limit), 500))
        if jid:
            self._manageable(p, jid)
            rows = self.store.query("SELECT id FROM job_runs WHERE job_id=? ORDER BY created_at DESC LIMIT ?", (jid, limit))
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
        path = self.settings.runs_dir / rid / f"{task_key}.log"
        if path.is_file():      # the node that ran (or is running) the task has the log locally
            size = path.stat().st_size
            offset = max(0, min(int(offset), size))
            with path.open("rb") as f:
                f.seek(offset)
                chunk = f.read(MAX_LOG_CHUNK)
        else:                   # otherwise it was uploaded to blob when the task attempt ended
            runs = self.settings.storage.fs("runs")
            rel = f"{rid}/{task_key}.log"
            if not (self.settings.storage.remote and runs.is_file(rel)):
                return {"offset": 0, "text": "", "size": 0}
            data = runs.read_bytes(rel)
            size = len(data)
            offset = max(0, min(int(offset), size))
            chunk = data[offset:offset + MAX_LOG_CHUNK]
        return {"offset": offset + len(chunk), "text": chunk.decode("utf-8", errors="replace"), "size": size}

    # ================================================================== lineage per run (Admin)
    def run_lineage(self, p: Principal, limit: int = 50, job_id: str | None = None) -> list[dict]:
        """Recent runs with, per task: node, script version, and the tables / connections it read and wrote."""
        if not p.is_admin:
            raise PermissionDenied("Only admins can view run lineage")
        limit = max(1, min(int(limit), 500))
        if job_id:
            ids = [r["id"] for r in self.store.query(
                "SELECT id FROM job_runs WHERE job_id=? ORDER BY created_at DESC LIMIT ?", (job_id, limit))]
        else:
            ids = [r["id"] for r in self.store.query("SELECT id FROM job_runs ORDER BY created_at DESC LIMIT ?", (limit,))]
        out = []
        for rid in ids:
            run = self._run(rid)
            for t in run["tasks"]:
                t["reads"] = [r["source"] for r in self.store.query(
                    "SELECT DISTINCT source FROM lineage WHERE run_id=? AND task_key=? AND source != '' ORDER BY source",
                    (rid, t["task_key"]))]
                t["writes"] = [r["target"] for r in self.store.query(
                    "SELECT DISTINCT target FROM lineage WHERE run_id=? AND task_key=? ORDER BY target",
                    (rid, t["task_key"]))]
                t["cells"] = self._cells(rid, t["task_key"])
            run.pop("parameters", None)
            run.pop("definition", None)
            out.append(run)
        return out

    def _cells(self, rid: str, key: str) -> list[dict]:
        """What each cell of a notebook task read and wrote."""
        cells: dict[str, dict] = {}
        for r in self.store.query("SELECT cell, source, target FROM lineage WHERE run_id=? AND task_key=? AND cell IS NOT NULL"
                                  " ORDER BY rowid", (rid, key)):
            c = cells.setdefault(r["cell"], {"cell": r["cell"], "reads": [], "writes": []})
            for side, name in (("reads", r["source"]), ("writes", r["target"])):
                if name and name not in c[side]:
                    c[side].append(name)
        return list(cells.values())

    # ================================================================== scheduler
    def tick(self, now: datetime | None = None) -> list[str]:
        """Fire every job whose cron time fell due within the grace window. Returns new run ids."""
        now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        fired = []
        for row in self.store.query(
                "SELECT id, owner, cron, timezone FROM jobs WHERE cron IS NOT NULL AND schedule_paused=0"):
            try:
                tz = ZoneInfo(row["timezone"])
                due = croniter(row["cron"], now.astimezone(tz)).get_prev(datetime).astimezone(timezone.utc)
            except Exception:  # noqa: BLE001 - one bad schedule must not stop the others
                continue
            if (now - due).total_seconds() > SCHEDULE_GRACE_SECONDS:
                continue
            if self.store.query_one("SELECT 1 FROM job_runs WHERE job_id=? AND status='PENDING'", (row["id"],)):
                continue    # one run is already waiting: a slow job must not pile up scheduled runs
            try:
                run = self.run_now(Principal.system(), row["id"], trigger="SCHEDULE",
                                   scheduled_for=due.isoformat(timespec="seconds"))
                fired.append(run["id"])
            except (Conflict, BadRequest):
                continue  # already fired for this slot, or script missing
        return fired

    def _upkeep_loop(self, tick_seconds: float, scheduler: bool) -> None:
        wait_for = 0.0
        while not self._stop.wait(wait_for):
            wait_for = min(tick_seconds, max(0.5, self.queue.lease_seconds / 3))
            try:
                self.queue.maintain()
                self.rt.notebooks.maintain(self.queue.lease_seconds)
                if scheduler:
                    self.tick()
            except Exception:  # noqa: BLE001
                log.exception("Scheduler pass failed; trying again")


def _rmtree(path: Path, root: Path) -> None:
    if path.exists() and is_within(path, root) and path.resolve() != root.resolve():
        shutil.rmtree(path, ignore_errors=True)
