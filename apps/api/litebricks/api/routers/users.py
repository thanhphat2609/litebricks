"""Sign-in, users, groups and access tokens."""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from ...catalog.google import CALLBACK, GoogleSignIn
from ...catalog.models import Principal
from ...errors import LiteBricksError, NotFound, PermissionDenied, Unauthenticated
from ...runtime import Runtime
from ..deps import current_principal, get_rt

router = APIRouter(tags=["lite"])
STATE_COOKIE, TICKET_COOKIE = "lb_state", "lb_ticket"
LOGIN = "/api/2.0/auth/google"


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


class GoogleLogin(BaseModel):
    name: str | None = None


def _google(rt: Runtime, request: Request) -> GoogleSignIn:
    if rt.settings.auth_mode != "google":
        raise NotFound("Google Sign-In is not enabled on this server")
    rt.accounts.throttle(request.client.host if request.client else "unknown")
    return rt.accounts.google


def _cookie(rt: Runtime, r: Response, name: str, value: str, path: str) -> None:
    secure = rt.settings.public_url.startswith("https://")
    r.set_cookie(name, value, max_age=600, path=path, secure=secure, httponly=True, samesite="lax")


@router.get("/api/2.0/auth/google/start", include_in_schema=False)
def google_start(request: Request, rt: Runtime = Depends(get_rt)):
    url, state = _google(rt, request).start()
    r = RedirectResponse(url, 302, headers={"Cache-Control": "no-store"})
    _cookie(rt, r, STATE_COOKIE, state, CALLBACK)
    return r


@router.get(CALLBACK, include_in_schema=False)
def google_callback(request: Request, code: str = "", state: str = "", error: str = "", rt: Runtime = Depends(get_rt)):
    """Google sends the browser back to here. The ticket stays in a cookie, so nobody can hand it to another person."""
    google = _google(rt, request)
    try:
        if error or not code:
            raise Unauthenticated("The sign-in was canceled")
        ticket = google.finish(code, state, request.cookies.get(STATE_COOKIE, ""))
        r = RedirectResponse("/#google", 302)
        _cookie(rt, r, TICKET_COOKIE, ticket, LOGIN)
    except LiteBricksError as e:
        r = RedirectResponse(f"/#{urlencode({'error': e.message})}", 302)
    r.headers["Cache-Control"] = "no-store"
    r.delete_cookie(STATE_COOKIE, path=CALLBACK)
    return r


@router.post(LOGIN)
def google_login(body: GoogleLogin, request: Request, response: Response, rt: Runtime = Depends(get_rt)):
    _google(rt, request)
    result = rt.accounts.google_login(request.cookies.get(TICKET_COOKIE, ""), body.name)
    if result["status"] == "OK":
        response.delete_cookie(TICKET_COOKIE, path=LOGIN)
    return result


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


@router.get("/api/2.0/groups")
def groups(p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    _admin(p)
    return {"groups": [{"name": g, "members": m} for g, m in rt.catalog.list_groups().items()]}


@router.post("/api/2.0/groups", status_code=201)
def create_group(body: GroupCreate, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    _admin(p)
    g = rt.catalog.create_group(body.name)
    rt.store.audit(p.name, "CREATE_GROUP", g.name)
    return {"name": g.name}


@router.post("/api/2.0/groups/{group}/members", status_code=204)
def add_member(group: str, body: MemberAdd, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    _admin(p)
    rt.catalog.add_group_member(group, body.member)
    rt.store.audit(p.name, "ADD_GROUP_MEMBER", group, detail={"member": body.member})


@router.delete("/api/2.0/groups/{group}/members/{member}", status_code=204)
def remove_member(group: str, member: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    _admin(p)
    rt.catalog.remove_group_member(group, member)
    rt.store.audit(p.name, "REMOVE_GROUP_MEMBER", group, detail={"member": member})


@router.post("/api/2.0/tokens", status_code=201)
def create_token(body: TokenCreate, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return {"token": rt.catalog.create_token(p, body.user or p.name, body.comment, body.lifetime_seconds)}


@router.get("/api/2.0/tokens")
def list_tokens(p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return {"tokens": rt.catalog.list_tokens(p)}


@router.delete("/api/2.0/tokens/{token_id}", status_code=204)
def revoke_token(token_id: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    rt.catalog.revoke_token(p, token_id)
