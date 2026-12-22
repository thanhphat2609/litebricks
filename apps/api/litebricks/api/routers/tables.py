"""Tables and views: list, look at, compact, drop, history and lineage. Their data is changed with SQL."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from ...catalog.models import Principal
from ...errors import BadRequest
from ...runtime import Runtime
from ...storage import is_remote
from ..deps import current_principal, get_rt

router = APIRouter(prefix="/api/2.1/unity-catalog", tags=["unity-catalog"])


class ExternalTableCreate(BaseModel):
    name: str  # catalog.schema.table
    storage_location: str
    comment: str | None = None


class Update(BaseModel):
    comment: str | None = None
    owner: str | None = None


@router.get("/tables")
def list_tables(
    catalog_name: str, schema_name: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)
):
    return {"tables": [t.model_dump() for t in rt.catalog.list_tables(p, catalog_name, schema_name)]}


@router.post("/tables", status_code=201)
def create_external_table(
    body: ExternalTableCreate, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)
):
    """Register an existing Delta table at a path (admin only). Create new tables with SQL."""
    if not rt.settings.storage.is_delta(
        body.storage_location if is_remote(body.storage_location) else str(Path(body.storage_location).expanduser())
    ):
        raise BadRequest("storage_location must be an existing Delta table (a directory containing _delta_log)")
    import pyarrow as pa

    info = rt.tables.create_table(p, body.name, pa.schema([]), body.comment, external_location=body.storage_location)
    return info.model_dump()


@router.get("/tables/{full_name}")
def get_table(full_name: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    d = rt.tables.describe(p, full_name)
    if d["table_type"] == "VIEW":
        res = rt.sql.execute(p, f"SELECT * FROM {d['full_name']} LIMIT 0", record=False)
        d["columns"] = [
            {"name": c["name"], "type": c["type"], "nullable": True, "position": i} for i, c in enumerate(res.columns)
        ]
    return d


@router.delete("/tables/{full_name}", status_code=204)
def delete_table(full_name: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    rt.tables.drop(p, full_name)


@router.post("/tables/{full_name}/optimize")
def optimize_table(full_name: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    """Join the small files of a table."""
    return rt.tables.optimize(p, full_name)


@router.patch("/tables/{full_name}")
def update_table(
    full_name: str, body: Update, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)
):
    return rt.catalog.update_table(p, full_name, body.comment, body.owner).model_dump()


@router.get("/tables/{full_name}/preview")
def preview_table(
    full_name: str,
    limit: int = Query(100, ge=1, le=1000),
    p: Principal = Depends(current_principal),
    rt: Runtime = Depends(get_rt),
):
    info = rt.catalog.get_table(p, full_name)
    return rt.sql.execute(p, f"SELECT * FROM {info.full_name}", limit=limit, record=False).to_dict()


@router.get("/tables/{full_name}/history")
def table_history(
    full_name: str,
    limit: int = Query(50, ge=1, le=500),
    p: Principal = Depends(current_principal),
    rt: Runtime = Depends(get_rt),
):
    return {"history": rt.tables.history(p, full_name, limit)}


@router.get("/tables/{full_name}/lineage")
def table_lineage(full_name: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.catalog.get_lineage(p, full_name)
