"""SQL statements, jobs/runs, workspace files, volume files, admin & compute info."""
from __future__ import annotations

import platform
import sys
from pathlib import Path

import duckdb
import deltalake
import polars as pl
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ... import __version__
from ...catalog.models import Principal
from ...errors import BadRequest, NotFound, PermissionDenied
from ...notebooks.service import QUEUE as NOTEBOOK_QUEUE
from ...runtime import Runtime
from ..deps import current_principal, get_rt

router = APIRouter(tags=["lite"])

MAX_UPLOAD_BYTES = 500 * 1024 * 1024


# ================================================================ SQL
class StatementIn(BaseModel):
    statement: str
    catalog: str | None = None
    schema_name: str | None = Field(None, alias="schema")
    row_limit: int | None = Field(None, ge=1)

    model_config = {"populate_by_name": True}


@router.post("/api/2.0/sql/statements")
def run_statement(body: StatementIn, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.sql.execute(p, body.statement, body.catalog, body.schema_name, body.row_limit).to_dict()


@router.get("/api/2.0/sql/history")
def query_history(limit: int = Query(100, ge=1, le=1000), p: Principal = Depends(current_principal),
                  rt: Runtime = Depends(get_rt)):
    return {"queries": rt.catalog.list_query_history(p, limit)}


# ================================================================ jobs
class TaskIn(BaseModel):
    task_key: str
    file_path: str
    parameters: dict = {}
    depends_on: list[str] = []
    max_retries: int = 0
    retry_delay_seconds: int = 0
    timeout_seconds: int | None = None
    queue: str | None = None


class ScheduleIn(BaseModel):
    cron: str
    timezone: str = "UTC"
    paused: bool = False


class JobCreate(BaseModel):
    name: str
    description: str | None = None
    tasks: list[TaskIn]
    schedule: ScheduleIn | None = None
    max_concurrent_runs: int = 1
    timeout_seconds: int | None = None
    parameters: dict = {}


class JobUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    tasks: list[TaskIn] | None = None
    schedule: ScheduleIn | None = None
    max_concurrent_runs: int | None = None
    timeout_seconds: int | None = None
    parameters: dict | None = None


class RunNow(BaseModel):
    parameters: dict = {}


class YamlText(BaseModel):
    content: str


class YamlPath(BaseModel):
    path: str


@router.post("/api/2.1/jobs/yaml/validate")
def validate_yaml(body: YamlText, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    """Check a pipeline YAML without saving anything; returns the normalised definition or a 400 with the reason."""
    return rt.jobs.validate_yaml(body.content)


@router.post("/api/2.1/jobs/yaml/sync")
def sync_yaml(body: YamlPath, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    """Create or update the job defined by a YAML file in the workspace."""
    return rt.jobs.sync_yaml(p, body.path)


@router.get("/api/2.1/jobs/{job_id}/yaml")
def export_yaml(job_id: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return {"content": rt.jobs.export_yaml(p, job_id)}


@router.get("/api/2.0/lineage/runs")
def run_lineage(job_id: str | None = None, limit: int = Query(50, ge=1, le=500),
                p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    """Admin: recent runs with the node, script version, YAML version, and tables / connections read and written per task."""
    return {"runs": rt.jobs.run_lineage(p, limit, job_id)}


@router.get("/api/2.1/jobs")
def list_jobs(p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return {"jobs": rt.jobs.list_jobs(p)}


@router.post("/api/2.1/jobs", status_code=201)
def create_job(body: JobCreate, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    s = body.schedule
    return rt.jobs.create_job(
        p, body.name, [t.model_dump() for t in body.tasks], body.description,
        cron=s.cron if s else None, timezone_name=s.timezone if s else "UTC",
        schedule_paused=s.paused if s else False, max_concurrent_runs=body.max_concurrent_runs,
        timeout_seconds=body.timeout_seconds, parameters=body.parameters)


@router.get("/api/2.1/jobs/runs")
def list_runs(job_id: str | None = None, limit: int = Query(50, ge=1, le=500),
              p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return {"runs": rt.jobs.list_runs(p, job_id, limit)}


@router.get("/api/2.1/jobs/runs/{run_id}")
def get_run(run_id: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.jobs.get_run(p, run_id)


@router.post("/api/2.1/jobs/runs/{run_id}/cancel")
def cancel_run(run_id: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.jobs.cancel_run(p, run_id)


@router.post("/api/2.1/jobs/runs/{run_id}/repair")
def repair_run(run_id: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    """Run the failed and skipped tasks of a finished run again."""
    return rt.jobs.repair_run(p, run_id)


@router.get("/api/2.1/jobs/runs/{run_id}/tasks/{task_key}/log")
def task_log(run_id: str, task_key: str, offset: int = Query(0, ge=0), p: Principal = Depends(current_principal),
             rt: Runtime = Depends(get_rt)):
    return rt.jobs.get_task_log(p, run_id, task_key, offset)


@router.get("/api/2.1/jobs/{job_id}")
def get_job(job_id: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.jobs.get_job(p, job_id)


@router.patch("/api/2.1/jobs/{job_id}")
def update_job(job_id: str, body: JobUpdate, p: Principal = Depends(current_principal),
               rt: Runtime = Depends(get_rt)):
    f: dict = {}
    sent = body.model_fields_set
    for k in ("name", "description", "max_concurrent_runs", "timeout_seconds", "parameters"):
        if k in sent:
            f[k] = getattr(body, k)
    if "tasks" in sent:
        f["tasks"] = [t.model_dump() for t in body.tasks] if body.tasks is not None else None
    if "schedule" in sent:
        s = body.schedule
        f.update(cron=s.cron if s else None, timezone_name=s.timezone if s else "UTC",
                 schedule_paused=s.paused if s else False)
    return rt.jobs.update_job(p, job_id, **f)


@router.delete("/api/2.1/jobs/{job_id}", status_code=204)
def delete_job(job_id: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    rt.jobs.delete_job(p, job_id)


@router.post("/api/2.1/jobs/{job_id}/run-now", status_code=202)
def run_now(job_id: str, body: RunNow | None = None, p: Principal = Depends(current_principal),
            rt: Runtime = Depends(get_rt)):
    return rt.jobs.run_now(p, job_id, body.parameters if body else None)


# ================================================================ workspace
class FileWrite(BaseModel):
    path: str
    content: str
    overwrite: bool = True


class PathIn(BaseModel):
    path: str


class MoveIn(BaseModel):
    source: str
    destination: str


@router.get("/api/2.0/workspace/list")
def ws_list(path: str = "", p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return {"objects": rt.workspace.list(p, path), "home": rt.workspace.home(p)}


@router.get("/api/2.0/workspace/file")
def ws_read(path: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.workspace.read(p, path)


@router.put("/api/2.0/workspace/file")
def ws_write(body: FileWrite, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.workspace.write(p, body.path, body.content, body.overwrite)


@router.post("/api/2.0/workspace/mkdirs")
def ws_mkdirs(body: PathIn, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.workspace.mkdirs(p, body.path)


@router.post("/api/2.0/workspace/move")
def ws_move(body: MoveIn, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.workspace.move(p, body.source, body.destination)


@router.delete("/api/2.0/workspace", status_code=204)
def ws_delete(path: str, recursive: bool = False, p: Principal = Depends(current_principal),
              rt: Runtime = Depends(get_rt)):
    rt.workspace.delete(p, path, recursive)


# ================================================================ volume files
def _vol_target(rt: Runtime, p: Principal, path: str, write: bool) -> Path:
    return rt.catalog.resolve_volume_path(p, path, write=write)


@router.get("/api/2.0/fs/list")
def fs_list(path: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    d = _vol_target(rt, p, path, write=False)
    if not d.is_dir():
        raise BadRequest(f"'{path}' is not a directory")
    base = path.rstrip("/")
    items = [{"name": c.name, "path": f"{base}/{c.name}", "type": "DIRECTORY" if c.is_dir() else "FILE",
              "size": None if c.is_dir() else c.stat().st_size} for c in d.iterdir()]
    return {"files": sorted(items, key=lambda e: (e["type"] != "DIRECTORY", e["name"].lower()))}


@router.get("/api/2.0/fs/download")
def fs_download(path: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    f = _vol_target(rt, p, path, write=False)
    if not f.is_file():
        raise NotFound(f"File '{path}' does not exist")
    return FileResponse(f, filename=f.name)


@router.put("/api/2.0/fs/upload", status_code=201)
async def fs_upload(request: Request, path: str, overwrite: bool = True, p: Principal = Depends(current_principal),
                    rt: Runtime = Depends(get_rt)):
    target = _vol_target(rt, p, path, write=True)
    if target.is_dir():
        raise BadRequest("Target is a directory")
    if target.exists() and not overwrite:
        raise BadRequest("File exists and overwrite=false")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".part")
    size = 0
    try:
        with tmp.open("wb") as out:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise BadRequest(f"Upload exceeds {MAX_UPLOAD_BYTES // 1024 // 1024} MB")
                out.write(chunk)
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)
    return {"path": path, "size": size}


@router.delete("/api/2.0/fs", status_code=204)
def fs_delete(path: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    t = _vol_target(rt, p, path, write=True)
    if not t.exists():
        raise NotFound(f"'{path}' does not exist")
    if t.is_dir():
        import shutil
        shutil.rmtree(t)
    else:
        t.unlink()


# ================================================================ users / tokens / audit / compute
class UserCreate(BaseModel):
    name: str
    is_admin: bool = False


class GroupCreate(BaseModel):
    name: str


class MemberAdd(BaseModel):
    member: str


class TokenCreate(BaseModel):
    user: str | None = None
    comment: str | None = None
    lifetime_seconds: int | None = None


def _admin(p: Principal) -> None:
    if not p.is_admin:
        raise PermissionDenied("Admin only")


@router.get("/api/health")
def health():
    return {"status": "ok", "version": __version__}


class EmailLogin(BaseModel):
    email: str
    name: str | None = None


@router.get("/api/2.0/auth/config")
def auth_config(rt: Runtime = Depends(get_rt)):
    """Tells the login page which form to show. Never reveals the admin address."""
    return {"mode": rt.settings.auth_mode}


@router.post("/api/2.0/auth/email")
def email_login(body: EmailLogin, request: Request, rt: Runtime = Depends(get_rt)):
    """Demo email sign-in (LITEBRICKS_AUTH_MODE=email). Unverified: see catalog/accounts.py before enabling it anywhere public."""
    rt.accounts.throttle(request.client.host if request.client else "unknown")
    return rt.accounts.login(body.email, body.name)


@router.get("/api/2.0/me")
def me(p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    prof = rt.accounts.profile(p.name) or {}
    return {"name": p.name, "is_admin": p.is_admin, "groups": sorted(p.groups), "home": rt.workspace.ensure_home(p),
            "database": rt.databases.ensure(p),
            "display_name": prof.get("display_name") or p.name, "email": prof.get("email")}


@router.get("/api/2.0/principals")
def principals(p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return {"principals": rt.catalog.list_principals()}


@router.post("/api/2.0/users", status_code=201)
def create_user(body: UserCreate, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    _admin(p)
    u = rt.catalog.create_user(body.name, body.is_admin)
    rt.store.audit(p.name, "CREATE_USER", u.name)
    return {"name": u.name, "is_admin": u.is_admin}


@router.post("/api/2.0/groups", status_code=201)
def create_group(body: GroupCreate, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    _admin(p)
    g = rt.catalog.create_group(body.name)
    return {"name": g.name}


@router.post("/api/2.0/groups/{group}/members", status_code=204)
def add_member(group: str, body: MemberAdd, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    _admin(p)
    rt.catalog.add_group_member(group, body.member)


@router.post("/api/2.0/tokens", status_code=201)
def create_token(body: TokenCreate, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return {"token": rt.catalog.create_token(p, body.user or p.name, body.comment, body.lifetime_seconds)}


@router.get("/api/2.0/tokens")
def list_tokens(p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return {"tokens": rt.catalog.list_tokens(p)}


@router.delete("/api/2.0/tokens/{token_id}", status_code=204)
def revoke_token(token_id: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    rt.catalog.revoke_token(p, token_id)


@router.get("/api/2.0/audit")
def audit(limit: int = Query(200, ge=1, le=5000), p: Principal = Depends(current_principal),
          rt: Runtime = Depends(get_rt)):
    return {"events": rt.catalog.list_audit(p, limit)}


@router.get("/api/2.0/compute")
def compute(p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    s = rt.settings
    status = rt.jobs.queue.status([*s.queues, NOTEBOOK_QUEUE])
    open_notebooks = rt.notebooks.counts()
    for q in status["queues"]:
        if q["name"] == NOTEBOOK_QUEUE:
            q.update(waiting=open_notebooks.get("QUEUED", 0), running=open_notebooks.get("RUNNING", 0))
    return {
        "engines": [
            {"name": "DuckDB", "role": "SQL warehouse", "version": duckdb.__version__,
             "threads": s.duckdb_threads, "memory_limit": s.duckdb_memory_limit,
             "query_timeout_seconds": s.query_timeout_seconds},
            {"name": "Polars", "role": "Python data work", "version": pl.__version__},
            {"name": "delta-rs", "role": "Delta Lake table format", "version": deltalake.__version__},
        ],
        "python": sys.version.split()[0], "platform": platform.platform(),
        "execution": s.execution, "default_queue": s.default_queue,
        **status,
        "active_runs": len([r for r in rt.jobs.list_runs(p, None, 200) if r["status"] in ("PENDING", "RUNNING")]),
        "data_home": str(s.home) if p.is_admin else None,
    }
