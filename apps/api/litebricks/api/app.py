"""FastAPI application factory."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .. import __version__
from ..errors import LiteBricksError
from ..runtime import Runtime
from .routers import files, jobs, notebooks, routing, sql, system, tables, uc, upkeep, users, workspace

log = logging.getLogger("litebricks")
STATIC_DIR = Path(__file__).resolve().parent.parent / "ui" / "static"
ADMIN_TOKEN_FILE = "admin_token"


class Assets(StaticFiles):
    """Built UI files. Their names change with their content, so a browser may keep them for good."""

    def file_response(self, *args, **kwargs):
        r = super().file_response(*args, **kwargs)
        r.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return r


def _ensure_admin_token(rt: Runtime) -> Path:
    """Create a bootstrap admin token once; it lives on the server's disk like a local credential."""
    path = rt.settings.home / ADMIN_TOKEN_FILE
    if not path.exists():
        path.write_text(rt.catalog.create_token(rt.principal("admin"), "admin", "bootstrap"), encoding="utf-8")
        with suppress(OSError):
            path.chmod(0o600)
    return path


def create_app(rt: Runtime, run_scheduler: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        rt.jobs.start(scheduler=run_scheduler)
        if run_scheduler:
            rt.upkeep.start()
        yield
        rt.close()

    app = FastAPI(
        title="LiteBricks",
        version=__version__,
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6)
    app.state.rt = rt
    if not rt.settings.auth_disabled:
        _ensure_admin_token(rt)

    @app.exception_handler(LiteBricksError)
    async def _handle(_: Request, e: LiteBricksError):
        return JSONResponse(status_code=e.status_code, content={"error_code": e.error_code, "message": e.message})

    @app.exception_handler(Exception)
    async def _handle_unexpected(_: Request, e: Exception):
        log.exception("Unhandled error")
        return JSONResponse(status_code=500, content={"error_code": "INTERNAL_ERROR", "message": str(e)})

    for r in (uc, tables, sql, jobs, workspace, files, users, system, notebooks, routing, upkeep):
        app.include_router(r.router)

    index = STATIC_DIR / "index.html"
    if index.is_file():
        if (STATIC_DIR / "assets").is_dir():
            app.mount("/assets", Assets(directory=STATIC_DIR / "assets"), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa(full_path: str):
            if full_path.startswith("api/"):
                return JSONResponse(
                    status_code=404, content={"error_code": "NOT_FOUND", "message": "Unknown API route"}
                )
            candidate = (STATIC_DIR / full_path).resolve()
            if full_path and candidate.is_file() and STATIC_DIR.resolve() in candidate.parents:
                return FileResponse(candidate)
            return FileResponse(index, headers={"Cache-Control": "no-cache"})  # names the current asset files
    else:

        @app.get("/", include_in_schema=False)
        def root():
            return {
                "name": "LiteBricks",
                "version": __version__,
                "message": "API is running. The UI has not been built yet (see apps/web/); API docs at /api/docs",
            }

    return app
