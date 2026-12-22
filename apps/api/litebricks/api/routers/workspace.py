"""Workspace files: list, read, write, move and delete."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ...catalog.models import Principal
from ...runtime import Runtime
from ..deps import current_principal, get_rt

router = APIRouter(tags=["lite"])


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
def ws_delete(
    path: str, recursive: bool = False, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)
):
    rt.workspace.delete(p, path, recursive)
