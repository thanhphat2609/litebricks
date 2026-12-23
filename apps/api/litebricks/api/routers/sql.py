"""SQL statements and the query history."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from ...catalog.models import Principal
from ...runtime import Runtime
from ..deps import current_principal, get_rt

router = APIRouter(tags=["lite"])


class StatementIn(BaseModel):
    statement: str
    catalog: str | None = None
    schema_name: str | None = Field(None, alias="schema")
    row_limit: int | None = Field(None, ge=1)
    id: str | None = Field(None, max_length=64)  # chosen by the caller, to stop the statement with

    model_config = {"populate_by_name": True}


@router.post("/api/2.0/sql/statements")
def run_statement(body: StatementIn, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.sql.execute(p, body.statement, body.catalog, body.schema_name, body.row_limit, stop_id=body.id).to_dict()


@router.post("/api/2.0/sql/statements/{statement_id}/cancel")
def stop_statement(statement_id: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    """Stop your own running statement. ``stopped`` is false when it needs more time to end."""
    return {"stopped": rt.sql.stops.stop(p.name, statement_id)}


@router.get("/api/2.0/sql/history")
def query_history(
    limit: int = Query(100, ge=1, le=1000), p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)
):
    return {"queries": rt.catalog.list_query_history(p, limit)}
