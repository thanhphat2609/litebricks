"""Jobs: run Python files from the workspace as tasks, with a DAG, retries, timeouts, cancel and cron.

Execution model
---------------
* A *job* is a list of *tasks*; each task is one ``.py`` file under the workspace directory.
* ``run_now`` (or the scheduler) creates a *run*; a worker thread executes it: tasks whose dependencies
  succeeded start in parallel, a failed task makes its dependants ``SKIPPED``.
* Every task attempt is a separate OS subprocess (the server's interpreter) with stdout/stderr appended
  to ``runs/<run_id>/<task_key>.log``. Run context reaches the script through ``LITEBRICKS_*`` env vars
  and the ``litebricks`` SDK.
* Jobs run *as the job owner*: the SDK enforces that principal's catalog privileges. A subprocess is not a
  security sandbox, though; see PLAN.md section 7.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from croniter import croniter

from ..catalog.models import Principal
from ..catalog.store import utcnow
from ..config import is_within
from ..errors import BadRequest, Conflict, NotFound, PermissionDenied
from .pipeline import dump_pipeline, parse_pipeline
from .pipeline import sha as pipeline_sha

if TYPE_CHECKING:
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

ACTIVE = ("PENDING", "RUNNING")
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
        self.store.ensure_columns("jobs", {"yaml_path": "TEXT", "yaml_sha": "TEXT"})
        self.store.ensure_columns("job_runs", {"yaml_path": "TEXT", "yaml_sha": "TEXT"})
        self.store.ensure_columns("task_runs", {"script_path": "TEXT", "script_sha": "TEXT", "host": "TEXT",
                                                "worker": "TEXT", "queue": "TEXT"})
        self.store.register_ddl("CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_yaml ON jobs(yaml_path)"
                                " WHERE yaml_path IS NOT NULL;")
        self._pool = ThreadPoolExecutor(max_workers=max(1, self.settings.max_parallel_runs),
                                        thread_name_prefix="lb-run")
        self._cancel: dict[str, threading.Event] = {}
        self._procs: dict[tuple[str, str], subprocess.Popen] = {}
        self._lock = threading.Lock()
        self._sched_thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._closed = False

    # ================================================================== lifecycle
    def start(self, scheduler: bool = True, tick_seconds: float = 10.0) -> None:
        """Fail runs orphaned by a previous crash, then start the cron scheduler."""
        self.recover()
        if scheduler and self._sched_thread is None:
            self._stop.clear()
            self._sched_thread = threading.Thread(
                target=self._scheduler_loop, args=(tick_seconds,), name="lb-scheduler", daemon=True)
            self._sched_thread.start()

    def shutdown(self) -> None:
        self._closed = True
        self._stop.set()
        with self._lock:
            for ev in self._cancel.values():
                ev.set()
            procs = list(self._procs.values())
        for proc in procs:
            self._kill_tree(proc)
        self._pool.shutdown(wait=True, cancel_futures=True)
        if self._sched_thread:
            self._sched_thread.join(timeout=5)
            self._sched_thread = None

    def recover(self) -> int:
        now = utcnow()
        with self.store.tx() as c:
            c.execute("UPDATE task_runs SET status='FAILED', ended_at=?, message='Server stopped while task was running'"
                      " WHERE status IN ('PENDING','RUNNING')", (now,))
            n = c.execute("UPDATE job_runs SET status='FAILED', ended_at=?, message='Server stopped while run was active'"
                          " WHERE status IN ('PENDING','RUNNING')", (now,)).rowcount
        return n

    # ================================================================== validation
    def _norm_task(self, raw: dict, position: int, owner: str) -> dict:
        key = str(raw.get("task_key", "")).strip()
        if not _KEY_RE.match(key):
            raise BadRequest(f"Invalid task_key '{key}': use letters, digits, '_' or '-' (max 64)")
        path = self._check_script(str(raw.get("file_path", "")), must_exist=True, owner=owner)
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
        return {"task_key": key, "file_path": path, "parameters": params, "depends_on": list(dict.fromkeys(deps)),
                "max_retries": retries, "retry_delay_seconds": delay,
                "timeout_seconds": int(timeout) if timeout is not None else None, "position": position}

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

    def _check_script(self, file_path: str, must_exist: bool, owner: str) -> str:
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
                   yaml_path: str | None = None, yaml_sha: str | None = None) -> dict:
        name = (name or "").strip()
        if not name or len(name) > 200:
            raise BadRequest("Job name is required (max 200 chars)")
        norm = [self._norm_task(t, i, p.name) for i, t in enumerate(tasks or [])]
        self._validate_dag(norm)
        self._validate_schedule(cron, timezone_name)
        if not 1 <= int(max_concurrent_runs) <= 50:
            raise BadRequest("max_concurrent_runs must be between 1 and 50")
        jid, now = uuid.uuid4().hex[:12], utcnow()
        with self.store.tx() as c:
            c.execute("INSERT INTO jobs(id, name, description, owner, cron, timezone, schedule_paused,"
                      " max_concurrent_runs, timeout_seconds, created_at, updated_at, yaml_path, yaml_sha)"
                      " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (jid, name, description, p.name, cron, timezone_name, int(schedule_paused),
                       int(max_concurrent_runs), timeout_seconds, now, now, yaml_path, yaml_sha))
            self._insert_tasks(c, jid, norm)
        self.store.audit(p.name, "CREATE_JOB", jid, detail={"name": name})
        return self._job(jid)

    def _insert_tasks(self, c, jid: str, tasks: list[dict]) -> None:
        c.executemany(
            "INSERT INTO job_tasks(job_id, task_key, file_path, parameters, depends_on, max_retries,"
            " retry_delay_seconds, timeout_seconds, position) VALUES (?,?,?,?,?,?,?,?,?)",
            [(jid, t["task_key"], t["file_path"], json.dumps(t["parameters"]), json.dumps(t["depends_on"]),
              t["max_retries"], t["retry_delay_seconds"], t["timeout_seconds"], t["position"]) for t in tasks])

    def _job(self, jid: str) -> dict:
        row = self.store.query_one("SELECT * FROM jobs WHERE id=?", (jid,))
        if row is None:
            raise NotFound(f"Job '{jid}' does not exist")
        tasks = self.store.query("SELECT * FROM job_tasks WHERE job_id=? ORDER BY position", (jid,))
        return {
            "id": row["id"], "name": row["name"], "description": row["description"], "owner": row["owner"],
            "schedule": ({"cron": row["cron"], "timezone": row["timezone"], "paused": bool(row["schedule_paused"])}
                         if row["cron"] else None),
            "max_concurrent_runs": row["max_concurrent_runs"], "timeout_seconds": row["timeout_seconds"],
            "created_at": row["created_at"], "updated_at": row["updated_at"],
            "yaml_path": row["yaml_path"], "yaml_sha": row["yaml_sha"],
            "tasks": [{"task_key": t["task_key"], "file_path": t["file_path"],
                       "parameters": _loads(t["parameters"], {}), "depends_on": _loads(t["depends_on"], []),
                       "max_retries": t["max_retries"], "retry_delay_seconds": t["retry_delay_seconds"],
                       "timeout_seconds": t["timeout_seconds"]} for t in tasks],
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
        with self.store.tx() as c:
            c.execute("UPDATE jobs SET name=?, description=?, cron=?, timezone=?, schedule_paused=?,"
                      " max_concurrent_runs=?, timeout_seconds=?, updated_at=? WHERE id=?",
                      (name, fields.get("description", job["description"]), cron, tz, int(bool(paused)), mcr,
                       fields.get("timeout_seconds", job["timeout_seconds"]), utcnow(), jid))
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
        if parameters is not None and not isinstance(parameters, dict):
            raise BadRequest("parameters must be an object")
        for t in job["tasks"]:  # fail fast if a file disappeared
            self._check_script(t["file_path"], must_exist=True, owner=job["owner"])
        active = self.store.query_one(
            "SELECT COUNT(*) n FROM job_runs WHERE job_id=? AND status IN ('PENDING','RUNNING')", (jid,))["n"]
        if active >= job["max_concurrent_runs"]:
            raise Conflict(f"Job already has {active} active run(s) (max_concurrent_runs={job['max_concurrent_runs']})")
        rid, now = uuid.uuid4().hex[:16], utcnow()
        try:
            with self.store.tx() as c:
                c.execute("INSERT INTO job_runs(id, job_id, status, trigger, run_as, parameters, scheduled_for,"
                          " created_at, yaml_path, yaml_sha) VALUES (?,?,?,?,?,?,?,?,?,?)",
                          (rid, jid, "PENDING", trigger, job["owner"], json.dumps(parameters or {}), scheduled_for, now,
                           job["yaml_path"], job["yaml_sha"]))
                c.executemany("INSERT INTO task_runs(run_id, task_key, status) VALUES (?,?,'PENDING')",
                              [(rid, t["task_key"]) for t in job["tasks"]])
        except Exception as e:
            if "UNIQUE" in str(e):
                raise Conflict("This scheduled run was already created") from None
            raise
        ev = threading.Event()
        with self._lock:
            self._cancel[rid] = ev
        self._pool.submit(self._execute_run, rid)
        self.store.audit(p.name, "RUN_JOB", jid, detail={"run_id": rid, "trigger": trigger})
        return self.get_run(p, rid) if trigger == "MANUAL" else self._run(rid)

    def _run(self, rid: str) -> dict:
        row = self.store.query_one(
            "SELECT r.*, j.name AS job_name FROM job_runs r JOIN jobs j ON j.id = r.job_id WHERE r.id=?", (rid,))
        if row is None:
            raise NotFound(f"Run '{rid}' does not exist")
        tasks = self.store.query("SELECT * FROM task_runs WHERE run_id=?", (rid,))
        order = {t["task_key"]: t["position"] for t in self.store.query(
            "SELECT task_key, position FROM job_tasks WHERE job_id=?", (row["job_id"],))}
        d = dict(row)
        d["parameters"] = _loads(d["parameters"], {})
        d["tasks"] = sorted(({k: t[k] for k in ("task_key", "status", "attempt", "started_at", "ended_at",
                                                 "exit_code", "message", "script_path", "script_sha", "host",
                                                 "worker", "queue")} for t in tasks),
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
        if run["status"] not in ACTIVE:
            raise Conflict(f"Run is already {run['status']}")
        with self._lock:
            ev = self._cancel.get(rid)
        if ev is None:
            raise Conflict("Run is not active in this server process")
        ev.set()
        self.store.audit(p.name, "CANCEL_RUN", rid)
        return self._run(rid)

    def wait(self, rid: str, timeout: float = 60.0) -> dict:
        """Block until a run is no longer active (tests, SDK, CLI)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            run = self._run(rid)
            if run["status"] not in ACTIVE:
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

    # ================================================================== execution
    def _execute_run(self, rid: str) -> None:
        ev = self._cancel[rid]
        try:
            run = self._run(rid)
            job = self._job(run["job_id"])
            if ev.is_set() or self._closed:
                self._finish_run(rid, "CANCELED", "Canceled before start")
                for t in job["tasks"]:
                    self._set_task(rid, t["task_key"], status="CANCELED", ended_at=utcnow())
                return
            self.store.execute("UPDATE job_runs SET status='RUNNING', started_at=? WHERE id=?", (utcnow(), rid))
            (self.settings.runs_dir / rid).mkdir(parents=True, exist_ok=True)
            tasks = {t["task_key"]: t for t in job["tasks"]}
            status = self._run_dag(run, job, tasks, ev)
            self._finish_run(rid, status)
        except Exception as e:  # never leave a run stuck in RUNNING
            self._finish_run(rid, "FAILED", f"Internal error: {e}")
        finally:
            with self._lock:
                self._cancel.pop(rid, None)

    def _run_dag(self, run: dict, job: dict, tasks: dict[str, dict], ev: threading.Event) -> str:
        rid = run["id"]
        final: dict[str, str] = {}
        pending = set(tasks)
        running: dict[Future, str] = {}
        with ThreadPoolExecutor(max_workers=min(8, max(1, len(tasks))), thread_name_prefix=f"lb-task-{rid[:6]}") as pool:
            while pending or running:
                if ev.is_set():
                    for k in list(pending):
                        pending.discard(k)
                        final[k] = "CANCELED"
                        self._set_task(rid, k, status="CANCELED", ended_at=utcnow(), message="Run canceled")
                for k in sorted(pending):
                    deps = tasks[k]["depends_on"]
                    if any(d not in final for d in deps):
                        continue
                    pending.discard(k)
                    if any(final[d] != "SUCCESS" for d in deps):
                        final[k] = "SKIPPED"
                        self._set_task(rid, k, status="SKIPPED", ended_at=utcnow(), message="Upstream task did not succeed")
                    else:
                        running[pool.submit(self._run_task, run, job, tasks[k], ev)] = k
                if running:
                    done, _ = wait(list(running), timeout=0.2, return_when=FIRST_COMPLETED)
                    for f in done:
                        k = running.pop(f)
                        try:
                            final[k] = f.result()
                        except Exception as e:  # noqa: BLE001
                            final[k] = "FAILED"
                            self._set_task(rid, k, status="FAILED", ended_at=utcnow(), message=f"Internal error: {e}")
        if ev.is_set() and any(s == "CANCELED" for s in final.values()):
            return "CANCELED"
        if any(s in ("FAILED", "TIMED_OUT") for s in final.values()):
            return "FAILED"
        return "SUCCESS"

    def _run_task(self, run: dict, job: dict, task: dict, ev: threading.Event) -> str:
        rid, key = run["id"], task["task_key"]
        log_path = self.settings.runs_dir / rid / f"{key}.log"
        timeout = task["timeout_seconds"] or job["timeout_seconds"]
        attempts = task["max_retries"] + 1
        status = "FAILED"
        for attempt in range(1, attempts + 1):
            if ev.is_set():
                status = "CANCELED"
                self._set_task(rid, key, status=status, ended_at=utcnow(), message="Run canceled")
                return status
            self._set_task(rid, key, status="RUNNING", attempt=attempt, started_at=utcnow(),
                           ended_at=None, exit_code=None,
                           message=f"Attempt {attempt}/{attempts}" if attempts > 1 else None)
            status, code, msg = self._spawn(run, job, task, attempt, log_path, timeout, ev)
            self._set_task(rid, key, status=status, ended_at=utcnow(), exit_code=code, message=msg)
            if status in ("SUCCESS", "CANCELED") or attempt == attempts:
                return status
            if ev.wait(task["retry_delay_seconds"]):
                status = "CANCELED"
                self._set_task(rid, key, status=status, ended_at=utcnow(), message="Run canceled")
                return status
        return status

    def _spawn(self, run: dict, job: dict, task: dict, attempt: int, log_path: Path,
               timeout: int | None, ev: threading.Event) -> tuple[str, int | None, str | None]:
        """Run one attempt. On blob storage the script's folder is first copied to local scratch, and the log is uploaded after."""
        st = self.settings.storage
        scratch = None
        self._record_task_origin(run["id"], task)
        try:
            script = self.settings.workspace_dir / task["file_path"]
            if st.remote:
                scratch = self.settings.home / "scratch" / f"{run['id']}-{task['task_key']}-{attempt}"
                folder = task["file_path"].replace("\\", "/").lstrip("/").rpartition("/")[0]
                try:
                    self.rt.workspace.fs.sync_down(folder, scratch / folder)
                except Exception as e:  # noqa: BLE001
                    with log_path.open("ab") as log:
                        log.write(f"Could not copy the script from blob storage: {e}\n".encode())
                    return "FAILED", None, f"Could not copy the script from blob storage: {e}"
                script = scratch / task["file_path"].replace("\\", "/").lstrip("/")
            return self._spawn_local(run, job, task, attempt, log_path, timeout, ev, script)
        finally:
            if scratch is not None:
                shutil.rmtree(scratch, ignore_errors=True)
            if st.remote and log_path.is_file():
                st.fs("runs").write_bytes(f"{run['id']}/{task['task_key']}.log", log_path.read_bytes())

    def _record_task_origin(self, rid: str, task: dict) -> None:
        """Remember which node ran the task and exactly which script content it ran (for the Admin lineage view)."""
        host = socket.gethostname()
        try:
            sha_ = pipeline_sha(self.rt.workspace.fs.read_bytes(task["file_path"].replace("\\", "/").lstrip("/")))
        except Exception:  # noqa: BLE001 - the later file check reports a missing script properly
            sha_ = None
        self._set_task(rid, task["task_key"], script_path=task["file_path"], script_sha=sha_, host=host,
                       worker=os.environ.get("LITEBRICKS_WORKER_ID") or host,
                       queue=os.environ.get("LITEBRICKS_QUEUE") or "default")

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
            run.pop("parameters", None)
            out.append(run)
        return out

    def _spawn_local(self, run: dict, job: dict, task: dict, attempt: int, log_path: Path,
                     timeout: int | None, ev: threading.Event, script: Path) -> tuple[str, int | None, str | None]:
        with log_path.open("ab") as log:
            header = f"\n=== {utcnow()} | task '{task['task_key']}' | attempt {attempt} | {task['file_path']} ===\n"
            log.write(header.encode())
            log.flush()
            try:
                self._check_script(task["file_path"], must_exist=True, owner=run["run_as"])
            except Exception as e:  # noqa: BLE001
                log.write(f"Task file rejected: {e}\n".encode())
                return "FAILED", None, f"Task file rejected: {e}"
            params = {**task["parameters"], **run["parameters"]}
            env = {**os.environ,
                   "LITEBRICKS_HOME": str(self.settings.home),
                   "LITEBRICKS_PRINCIPAL": run["run_as"],
                   "LITEBRICKS_RUN_ID": run["id"], "LITEBRICKS_JOB_ID": job["id"],
                   "LITEBRICKS_TASK_KEY": task["task_key"],
                   "LITEBRICKS_PARAMS": json.dumps(params),
                   "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
            if self.settings.storage_uri:   # the task must read and write the same storage as the server
                env["LITEBRICKS_STORAGE_URI"] = self.settings.storage_uri
            kwargs: dict[str, Any] = {}
            if os.name == "nt":
                kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
            else:
                kwargs["start_new_session"] = True
            proc = subprocess.Popen([sys.executable, "-u", str(script)], cwd=str(script.parent), env=env,
                                    stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kwargs)
            with self._lock:
                self._procs[(run["id"], task["task_key"])] = proc
            started = time.monotonic()
            try:
                while True:
                    try:
                        code = proc.wait(timeout=0.25)
                        break
                    except subprocess.TimeoutExpired:
                        pass
                    if ev.is_set():
                        self._kill_tree(proc)
                        proc.wait()
                        log.write(b"\n[litebricks] run canceled\n")
                        return "CANCELED", None, "Run canceled"
                    if timeout and time.monotonic() - started > timeout:
                        self._kill_tree(proc)
                        proc.wait()
                        log.write(f"\n[litebricks] timed out after {timeout}s\n".encode())
                        return "TIMED_OUT", None, f"Timed out after {timeout}s"
            finally:
                with self._lock:
                    self._procs.pop((run["id"], task["task_key"]), None)
            if code == 0:
                return "SUCCESS", 0, None
            return "FAILED", code, f"Exited with code {code}"

    @staticmethod
    def _kill_tree(proc: subprocess.Popen) -> None:
        if proc.poll() is not None:
            return
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, check=False)
            else:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass

    def _set_task(self, rid: str, key: str, **fields) -> None:
        cols = ", ".join(f"{k}=?" for k in fields)
        self.store.execute(f"UPDATE task_runs SET {cols} WHERE run_id=? AND task_key=?", (*fields.values(), rid, key))

    def _finish_run(self, rid: str, status: str, message: str | None = None) -> None:
        self.store.execute("UPDATE job_runs SET status=?, ended_at=?, message=COALESCE(?, message) WHERE id=?",
                           (status, utcnow(), message, rid))
        if status in ("FAILED", "CANCELED"):  # make sure no task is left pending/running
            self.store.execute(
                "UPDATE task_runs SET status=?, ended_at=? WHERE run_id=? AND status IN ('PENDING','RUNNING')",
                ("CANCELED" if status == "CANCELED" else "FAILED", utcnow(), rid))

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
            try:
                run = self.run_now(Principal.system(), row["id"], trigger="SCHEDULE",
                                   scheduled_for=due.isoformat(timespec="seconds"))
                fired.append(run["id"])
            except (Conflict, BadRequest):
                continue  # already fired for this slot, still running, or script missing
        return fired

    def _scheduler_loop(self, tick_seconds: float) -> None:
        while not self._stop.wait(tick_seconds):
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                pass


def _rmtree(path: Path, root: Path) -> None:
    import shutil
    if path.exists() and is_within(path, root) and path.resolve() != root.resolve():
        shutil.rmtree(path, ignore_errors=True)
