from __future__ import annotations

from fastapi import Depends, Request

from ..catalog.models import Principal
from ..runtime import DEFAULT_ADMIN, Runtime


def get_rt(request: Request) -> Runtime:
    return request.app.state.rt


def current_principal(request: Request, rt: Runtime = Depends(get_rt)) -> Principal:
    """Resolve the caller from ``Authorization: Bearer <token>`` (or admin when auth is disabled)."""
    if rt.settings.auth_disabled:
        return rt.principal(DEFAULT_ADMIN)
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else None
    return rt.catalog.authenticate(token)
