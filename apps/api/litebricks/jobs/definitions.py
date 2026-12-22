"""Create, change, list and delete jobs."""

from __future__ import annotations

import json
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from croniter import croniter

from ..catalog.models import Principal
from ..catalog.store import utcnow
from ..config import is_within
from ..errors import BadRequest, Conflict, NotFound, PermissionDenied
from .pipeline import dump_pipeline, parse_pipeline
from .pipeline import sha as pipeline_sha


def _loads(s: str | None, default):
    return json.loads(s) if s else default


def _rmtree(path: Path, root: Path) -> None:
    if path.exists() and is_within(path, root) and path.resolve() != root.resolve():
        shutil.rmtree(path, ignore_errors=True)


class JobDefinitions:
    def create_job(
        self,
        p: Principal,
        name: str,
        tasks: list[dict],
        description: str | None = None,
        cron: str | None = None,
        timezone_name: str = "UTC",
        schedule_paused: bool = False,
        max_concurrent_runs: int = 1,
        timeout_seconds: int | None = None,
        yaml_path: str | None = None,
        yaml_sha: str | None = None,
        parameters: dict | None = None,
    ) -> dict:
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
            c.execute(
                "INSERT INTO jobs(id, name, description, owner, cron, timezone, schedule_paused,"
                " max_concurrent_runs, timeout_seconds, created_at, updated_at, yaml_path, yaml_sha, parameters)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    jid,
                    name,
                    description,
                    p.name,
                    cron,
                    timezone_name,
                    int(schedule_paused),
                    int(max_concurrent_runs),
                    timeout_seconds,
                    now,
                    now,
                    yaml_path,
                    yaml_sha,
                    json.dumps(parameters or {}),
                ),
            )
            self._insert_tasks(c, jid, norm)
        self.store.audit(p.name, "CREATE_JOB", jid, detail={"name": name})
        return self._job(jid)

    def _insert_tasks(self, c, jid: str, tasks: list[dict]) -> None:
        c.executemany(
            "INSERT INTO job_tasks(job_id, task_key, file_path, parameters, depends_on, max_retries,"
            " retry_delay_seconds, timeout_seconds, position, queue) VALUES (?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    jid,
                    t["task_key"],
                    t["file_path"],
                    json.dumps(t["parameters"]),
                    json.dumps(t["depends_on"]),
                    t["max_retries"],
                    t["retry_delay_seconds"],
                    t["timeout_seconds"],
                    t["position"],
                    t["queue"],
                )
                for t in tasks
            ],
        )

    @staticmethod
    def _next_run(row) -> str | None:
        """When the schedule fires next (UTC); None without a schedule or while it is paused."""
        if not row["cron"] or row["schedule_paused"]:
            return None
        now = datetime.now(ZoneInfo(row["timezone"]))
        return croniter(row["cron"], now).get_next(datetime).astimezone(UTC).isoformat(timespec="seconds")

    def _job(self, jid: str) -> dict:
        row = self.store.query_one("SELECT * FROM jobs WHERE id=?", (jid,))
        if row is None:
            raise NotFound(f"Job '{jid}' does not exist")
        tasks = self.store.query("SELECT * FROM job_tasks WHERE job_id=? ORDER BY position", (jid,))
        return {
            "id": row["id"],
            "name": row["name"],
            "description": row["description"],
            "owner": row["owner"],
            "schedule": (
                {"cron": row["cron"], "timezone": row["timezone"], "paused": bool(row["schedule_paused"])}
                if row["cron"]
                else None
            ),
            "next_run_at": self._next_run(row),
            "max_concurrent_runs": row["max_concurrent_runs"],
            "timeout_seconds": row["timeout_seconds"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "yaml_path": row["yaml_path"],
            "yaml_sha": row["yaml_sha"],
            "parameters": _loads(row["parameters"], {}),
            "tasks": [
                {
                    "task_key": t["task_key"],
                    "file_path": t["file_path"],
                    "parameters": _loads(t["parameters"], {}),
                    "depends_on": _loads(t["depends_on"], []),
                    "max_retries": t["max_retries"],
                    "retry_delay_seconds": t["retry_delay_seconds"],
                    "timeout_seconds": t["timeout_seconds"],
                    "queue": t["queue"] or self.settings.default_queue,
                }
                for t in tasks
            ],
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
                    "SELECT id, status, started_at, ended_at FROM job_runs WHERE job_id=?"
                    " ORDER BY created_at DESC LIMIT 1",
                    (job["id"],),
                )
                job["last_run"] = dict(last) if last else None
                out.append(job)
        return out

    def update_job(self, p: Principal, jid: str, **fields) -> dict:
        job = self._manageable(p, jid)
        yaml_meta = fields.pop("_yaml", None)  # (path, sha) when called by sync_yaml
        if job["yaml_path"] and yaml_meta is None:
            raise Conflict(
                f"This job is defined by the YAML file '{job['yaml_path']}'. Edit that file and sync it "
                "(the YAML is the source of truth); delete the job to manage it by hand instead"
            )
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
            c.execute(
                "UPDATE jobs SET name=?, description=?, cron=?, timezone=?, schedule_paused=?,"
                " max_concurrent_runs=?, timeout_seconds=?, updated_at=?, parameters=? WHERE id=?",
                (
                    name,
                    fields.get("description", job["description"]),
                    cron,
                    tz,
                    int(bool(paused)),
                    mcr,
                    fields.get("timeout_seconds", job["timeout_seconds"]),
                    utcnow(),
                    json.dumps(parameters),
                    jid,
                ),
            )
            if tasks is not None:
                c.execute("DELETE FROM job_tasks WHERE job_id=?", (jid,))
                self._insert_tasks(c, jid, tasks)
            if yaml_meta:
                c.execute("UPDATE jobs SET yaml_path=?, yaml_sha=? WHERE id=?", (*yaml_meta, jid))
        self.store.audit(p.name, "UPDATE_JOB", jid)
        return self._job(jid)

    def validate_yaml(self, text: str) -> dict:
        """Parse a pipeline YAML (no side effects). Returns the normalised definition or raises BadRequest."""
        return parse_pipeline(text)

    def sync_yaml(self, p: Principal, path: str) -> dict:
        """Create or update the job defined by the YAML file at ``path`` (one job per YAML file)."""
        if not path or not path.lower().endswith((".yaml", ".yml")):
            raise BadRequest("A pipeline file must end in .yaml or .yml")
        f = self.rt.workspace.read(p, path)  # also checks that the caller may read this path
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
