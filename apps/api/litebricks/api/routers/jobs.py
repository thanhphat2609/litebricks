"""Jobs and their runs."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from ...catalog.models import Principal
from ...runtime import Runtime
from ..deps import current_principal, get_rt

router = APIRouter(tags=["lite"])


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
def run_lineage(
    job_id: str | None = None,
    limit: int = Query(50, ge=1, le=500),
    p: Principal = Depends(current_principal),
    rt: Runtime = Depends(get_rt),
):
    """Admin: recent runs with the node, script version, YAML version, and tables / connections read and written per
    task.
    """
    return {"runs": rt.jobs.run_lineage(p, limit, job_id)}


@router.get("/api/2.1/jobs")
def list_jobs(p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return {"jobs": rt.jobs.list_jobs(p)}


@router.post("/api/2.1/jobs", status_code=201)
def create_job(body: JobCreate, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    s = body.schedule
    return rt.jobs.create_job(
        p,
        body.name,
        [t.model_dump() for t in body.tasks],
        body.description,
        cron=s.cron if s else None,
        timezone_name=s.timezone if s else "UTC",
        schedule_paused=s.paused if s else False,
        max_concurrent_runs=body.max_concurrent_runs,
        timeout_seconds=body.timeout_seconds,
        parameters=body.parameters,
    )


@router.get("/api/2.1/jobs/runs")
def list_runs(
    job_id: str | None = None,
    limit: int = Query(50, ge=1, le=500),
    p: Principal = Depends(current_principal),
    rt: Runtime = Depends(get_rt),
):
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
def task_log(
    run_id: str,
    task_key: str,
    offset: int = Query(0, ge=0),
    p: Principal = Depends(current_principal),
    rt: Runtime = Depends(get_rt),
):
    return rt.jobs.get_task_log(p, run_id, task_key, offset)


@router.get("/api/2.1/jobs/{job_id}")
def get_job(job_id: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.jobs.get_job(p, job_id)


@router.patch("/api/2.1/jobs/{job_id}")
def update_job(job_id: str, body: JobUpdate, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    f: dict = {}
    sent = body.model_fields_set
    for k in ("name", "description", "max_concurrent_runs", "timeout_seconds", "parameters"):
        if k in sent:
            f[k] = getattr(body, k)
    if "tasks" in sent:
        f["tasks"] = [t.model_dump() for t in body.tasks] if body.tasks is not None else None
    if "schedule" in sent:
        s = body.schedule
        f.update(
            cron=s.cron if s else None,
            timezone_name=s.timezone if s else "UTC",
            schedule_paused=s.paused if s else False,
        )
    return rt.jobs.update_job(p, job_id, **f)


@router.delete("/api/2.1/jobs/{job_id}", status_code=204)
def delete_job(job_id: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    rt.jobs.delete_job(p, job_id)


@router.post("/api/2.1/jobs/{job_id}/run-now", status_code=202)
def run_now(
    job_id: str, body: RunNow | None = None, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)
):
    return rt.jobs.run_now(p, job_id, body.parameters if body else None)
