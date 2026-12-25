"""Which worker took which task (Admin > Routing)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from ...catalog.models import Principal
from ...errors import PermissionDenied
from ...runtime import Runtime
from ..deps import current_principal, get_rt


def admin(p: Principal = Depends(current_principal)) -> None:
    if not p.is_admin:
        raise PermissionDenied("Only admins can see the tasks of all workers")


router = APIRouter(prefix="/api/2.0/routing", tags=["routing"], dependencies=[Depends(admin)])


@router.get("")
def routing(days: int = Query(1, ge=1, le=90), rt: Runtime = Depends(get_rt)):
    return {"master": rt.settings.vm, **rt.jobs.queue.routing(list(rt.settings.queues), days)}


@router.get("/runs/{run_id}")
def route(run_id: str, rt: Runtime = Depends(get_rt)):
    return rt.jobs.queue.route(run_id)
