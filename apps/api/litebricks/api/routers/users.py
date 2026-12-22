"""Sign-in, users, groups and access tokens."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from ...catalog.models import Principal
from ...errors import PermissionDenied
from ...runtime import Runtime
from ..deps import current_principal, get_rt

router = APIRouter(tags=["lite"])


class UserCreate(BaseModel):
    name: str
    is_admin: bool = False


class GroupCreate(BaseModel):
    name: str


class MemberAdd(BaseModel):
    member: str


class TokenCreate(BaseModel):
    user: str | None = None
    comment: str | None = None
    lifetime_seconds: int | None = None


def _admin(p: Principal) -> None:
    if not p.is_admin:
        raise PermissionDenied("Admin only")


class EmailLogin(BaseModel):
    email: str
    name: str | None = None


@router.get("/api/2.0/auth/config")
def auth_config(rt: Runtime = Depends(get_rt)):
    """Tells the login page which form to show. Never reveals the admin address."""
    return {"mode": rt.settings.auth_mode}


@router.post("/api/2.0/auth/email")
def email_login(body: EmailLogin, request: Request, rt: Runtime = Depends(get_rt)):
    """Demo email sign-in (LITEBRICKS_AUTH_MODE=email). Unverified: see catalog/accounts.py before enabling it anywhere
    public.
    """
    rt.accounts.throttle(request.client.host if request.client else "unknown")
    return rt.accounts.login(body.email, body.name)


@router.get("/api/2.0/me")
def me(p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    prof = rt.accounts.profile(p.name) or {}
    return {
        "name": p.name,
        "is_admin": p.is_admin,
        "groups": sorted(p.groups),
        "home": rt.workspace.ensure_home(p),
        "database": rt.databases.ensure(p),
        "display_name": prof.get("display_name") or p.name,
        "email": prof.get("email"),
    }


@router.get("/api/2.0/principals")
def principals(p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return {"principals": rt.catalog.list_principals()}


@router.post("/api/2.0/users", status_code=201)
def create_user(body: UserCreate, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    _admin(p)
    u = rt.catalog.create_user(body.name, body.is_admin)
    rt.store.audit(p.name, "CREATE_USER", u.name)
    return {"name": u.name, "is_admin": u.is_admin}


@router.post("/api/2.0/groups", status_code=201)
def create_group(body: GroupCreate, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    _admin(p)
    g = rt.catalog.create_group(body.name)
    return {"name": g.name}


@router.post("/api/2.0/groups/{group}/members", status_code=204)
def add_member(group: str, body: MemberAdd, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    _admin(p)
    rt.catalog.add_group_member(group, body.member)


@router.post("/api/2.0/tokens", status_code=201)
def create_token(body: TokenCreate, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return {"token": rt.catalog.create_token(p, body.user or p.name, body.comment, body.lifetime_seconds)}


@router.get("/api/2.0/tokens")
def list_tokens(p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return {"tokens": rt.catalog.list_tokens(p)}


@router.delete("/api/2.0/tokens/{token_id}", status_code=204)
def revoke_token(token_id: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    rt.catalog.revoke_token(p, token_id)
