"""Notebooks: open, save, run cells, stop, restart. The page asks for ``state`` while something runs."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ...catalog.models import Principal
from ...runtime import Runtime
from ..deps import current_principal, get_rt

router = APIRouter(prefix="/api/2.0/notebooks", tags=["notebooks"])


class CellIn(BaseModel):
    kind: str
    source: str = ""
    name: str | None = None
    connection: str | None = None


class RunCellIn(CellIn):
    id: str


class PathIn(BaseModel):
    path: str


class SaveIn(PathIn):
    cells: list[CellIn]
    overwrite: bool = True


class RunIn(PathIn):
    cells: list[RunCellIn]


@router.get("")
def read(path: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.notebooks.read(p, path)


@router.put("")
def save(body: SaveIn, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.notebooks.write(p, body.path, [c.model_dump() for c in body.cells], body.overwrite)


@router.get("/state")
def state(
    path: str,
    session: str | None = None,
    since: int = 0,
    p: Principal = Depends(current_principal),
    rt: Runtime = Depends(get_rt),
):
    return rt.notebooks.state(p, path, session, since)


@router.post("/run")
def run(body: RunIn, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.notebooks.run(p, body.path, [c.model_dump() for c in body.cells])


@router.post("/interrupt")
def interrupt(body: PathIn, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    rt.notebooks.interrupt(p, body.path)
    return rt.notebooks.state(p, body.path)


@router.post("/restart")
def restart(body: PathIn, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    rt.notebooks.close(p, body.path)
    return rt.notebooks.state(p, body.path)
