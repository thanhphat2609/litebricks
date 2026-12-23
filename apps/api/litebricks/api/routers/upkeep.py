"""What needs a person: failed runs, where alerts go, and the clean-up that waits for a yes."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ...catalog.models import Principal
from ...runtime import Runtime
from ..deps import current_principal, get_rt

router = APIRouter(prefix="/api/2.0", tags=["upkeep"])


class ChannelIn(BaseModel):
    url: str | None = None


class LookIn(BaseModel):
    keep_days: int | None = None


class ApproveIn(BaseModel):
    runs: bool = False
    queries: bool = False
    tables: list[str] = []


@router.get("/attention")
def attention(p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return {"failed_runs": rt.upkeep.alerts.unseen(p), "cleanup": rt.upkeep.cleanup.waiting(p)}


@router.post("/attention/{run_id}/seen", status_code=204)
def seen(run_id: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    rt.upkeep.alerts.seen(p, run_id)


@router.get("/alerts/channel")
def channel(p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.upkeep.alerts.channel(p)


@router.put("/alerts/channel")
def set_channel(body: ChannelIn, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.upkeep.alerts.set_channel(p, body.url)


@router.post("/alerts/channel/test", status_code=204)
def test_channel(p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    rt.upkeep.alerts.test(p)


@router.get("/cleanup")
def cleanup(p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.upkeep.cleanup.state(p)


@router.post("/cleanup/look")
def look(body: LookIn, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    """Make a new list. Deletes nothing."""
    return rt.upkeep.cleanup.ask(p, body.keep_days)


@router.post("/cleanup/{cid}/later")
def later(cid: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.upkeep.cleanup.later(p, cid)


@router.post("/cleanup/{cid}/approve")
def approve(cid: str, body: ApproveIn, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    """Delete the chosen parts of this list, and nothing else."""
    return rt.upkeep.cleanup.approve(p, cid, body.runs, body.queries, body.tables)
