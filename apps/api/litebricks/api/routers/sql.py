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

    model_config = {"populate_by_name": True}


@router.post("/api/2.0/sql/statements")
def run_statement(body: StatementIn, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.sql.execute(p, body.statement, body.catalog, body.schema_name, body.row_limit).to_dict()


@router.get("/api/2.0/sql/history")
def query_history(
    limit: int = Query(100, ge=1, le=1000), p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)
):
    return {"queries": rt.catalog.list_query_history(p, limit)}
