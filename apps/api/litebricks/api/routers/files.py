"""Files in volumes: list, download, upload and delete."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse

from ...catalog.models import Principal
from ...errors import BadRequest, NotFound
from ...runtime import Runtime
from ..deps import current_principal, get_rt

router = APIRouter(tags=["lite"])


MAX_UPLOAD_BYTES = 500 * 1024 * 1024


def _vol_target(rt: Runtime, p: Principal, path: str, write: bool) -> Path:
    return rt.catalog.resolve_volume_path(p, path, write=write)


@router.get("/api/2.0/fs/list")
def fs_list(path: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    d = _vol_target(rt, p, path, write=False)
    if not d.is_dir():
        raise BadRequest(f"'{path}' is not a directory")
    base = path.rstrip("/")
    items = [
        {
            "name": c.name,
            "path": f"{base}/{c.name}",
            "type": "DIRECTORY" if c.is_dir() else "FILE",
            "size": None if c.is_dir() else c.stat().st_size,
        }
        for c in d.iterdir()
    ]
    return {"files": sorted(items, key=lambda e: (e["type"] != "DIRECTORY", e["name"].lower()))}


@router.get("/api/2.0/fs/download")
def fs_download(path: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    f = _vol_target(rt, p, path, write=False)
    if not f.is_file():
        raise NotFound(f"File '{path}' does not exist")
    return FileResponse(f, filename=f.name)


@router.put("/api/2.0/fs/upload", status_code=201)
async def fs_upload(
    request: Request,
    path: str,
    overwrite: bool = True,
    p: Principal = Depends(current_principal),
    rt: Runtime = Depends(get_rt),
):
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
