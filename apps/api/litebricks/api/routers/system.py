"""Health, the audit log, and what this server runs on."""

from __future__ import annotations

import platform
import sys

import deltalake
import duckdb
import polars as pl
from fastapi import APIRouter, Depends, Query

from ... import __version__
from ...catalog.models import Principal
from ...jobs.memory import machine
from ...notebooks.service import QUEUE as NOTEBOOK_QUEUE
from ...runtime import Runtime
from ..deps import current_principal, get_rt

router = APIRouter(tags=["lite"])


@router.get("/api/health")
def health():
    return {"status": "ok", "version": __version__}


@router.get("/api/2.0/audit")
def audit(
    limit: int = Query(200, ge=1, le=5000), p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)
):
    return {"events": rt.catalog.list_audit(p, limit)}


@router.get("/api/2.0/compute")
def compute(p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    s = rt.settings
    status = rt.jobs.queue.status([*s.queues, NOTEBOOK_QUEUE])
    this = {"name": s.vm, **machine(), "server": True}
    machines = [this, *({**m, "server": False} for m in status["machines"] if m["name"] != s.vm)]
    open_notebooks = rt.notebooks.counts()
    for q in status["queues"]:
        if q["name"] == NOTEBOOK_QUEUE:
            q.update(waiting=open_notebooks.get("QUEUED", 0), running=open_notebooks.get("RUNNING", 0))
    return {
        "engines": [
            {
                "name": "DuckDB",
                "role": "SQL warehouse",
                "version": duckdb.__version__,
                "threads": s.duckdb_threads,
                "memory_limit": s.duckdb_memory_limit,
                "query_timeout_seconds": s.query_timeout_seconds,
            },
            {
                "name": "Polars",
                "role": "Python data work",
                "version": pl.__version__,
                "memory_limit": s.sandbox_memory if s.sandbox == "docker" else None,
                "isolated": s.sandbox == "docker",
            },
            {"name": "delta-rs", "role": "Delta Lake table format", "version": deltalake.__version__},
        ],
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "execution": s.execution,
        "default_queue": s.default_queue,
        **status,
        "machines": machines,
        "heaviest": rt.jobs.queue.heaviest(None if p.is_admin else list(p.names)),
        "active_runs": len([r for r in rt.jobs.list_runs(p, None, 200) if r["status"] in ("PENDING", "RUNNING")]),
        "data_home": str(s.home) if p.is_admin else None,
    }
