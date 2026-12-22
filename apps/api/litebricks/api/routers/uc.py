"""Unity-Catalog-style endpoints: catalogs, schemas, volumes and permissions."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ...catalog.models import Principal
from ...runtime import Runtime
from ..deps import current_principal, get_rt

router = APIRouter(prefix="/api/2.1/unity-catalog", tags=["unity-catalog"])


class CatalogCreate(BaseModel):
    name: str
    comment: str | None = None


class SchemaCreate(BaseModel):
    catalog_name: str
    name: str
    comment: str | None = None


class Update(BaseModel):
    comment: str | None = None
    owner: str | None = None


class VolumeCreate(BaseModel):
    name: str  # catalog.schema.volume
    storage_location: str | None = None
    comment: str | None = None


class ConnectionCreate(BaseModel):
    name: str
    connection_type: str
    options: dict = {}
    password: str | None = None
    comment: str | None = None


class ConnectionUpdate(BaseModel):
    options: dict | None = None
    password: str | None = None
    comment: str | None = None
    owner: str | None = None


class PermissionChange(BaseModel):
    principal: str
    add: list[str] = []
    remove: list[str] = []


class Share(BaseModel):
    principal: str
    write: bool = False


class PermissionPatch(BaseModel):
    changes: list[PermissionChange]


# ---------------------------------------------------------------- catalogs
@router.get("/catalogs")
def list_catalogs(p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return {"catalogs": [c.model_dump() for c in rt.catalog.list_catalogs(p)]}


@router.post("/catalogs", status_code=201)
def create_catalog(body: CatalogCreate, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.catalog.create_catalog(p, body.name, body.comment).model_dump()


@router.get("/catalogs/{name}")
def get_catalog(name: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.catalog.get_catalog(p, name).model_dump()


@router.patch("/catalogs/{name}")
def update_catalog(name: str, body: Update, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.catalog.update_catalog(p, name, body.comment, body.owner).model_dump()


@router.delete("/catalogs/{name}", status_code=204)
def delete_catalog(
    name: str, force: bool = False, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)
):
    rt.catalog.delete_catalog(p, name, force)


# ---------------------------------------------------------------- schemas
@router.get("/schemas")
def list_schemas(catalog_name: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return {"schemas": [s.model_dump() for s in rt.catalog.list_schemas(p, catalog_name)]}


@router.post("/schemas", status_code=201)
def create_schema(body: SchemaCreate, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.catalog.create_schema(p, body.catalog_name, body.name, body.comment).model_dump()


@router.get("/schemas/{full_name}")
def get_schema(full_name: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.catalog.get_schema(p, full_name).model_dump()


@router.patch("/schemas/{full_name}")
def update_schema(
    full_name: str, body: Update, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)
):
    return rt.catalog.update_schema(p, full_name, body.comment, body.owner).model_dump()


@router.delete("/schemas/{full_name}", status_code=204)
def delete_schema(
    full_name: str, force: bool = False, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)
):
    rt.catalog.delete_schema(p, full_name, force)


# ---------------------------------------------------------------- volumes
@router.get("/volumes")
def list_volumes(
    catalog_name: str, schema_name: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)
):
    return {"volumes": [v.model_dump() for v in rt.catalog.list_volumes(p, catalog_name, schema_name)]}


@router.post("/volumes", status_code=201)
def create_volume(body: VolumeCreate, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.catalog.create_volume(p, body.name, body.storage_location, body.comment).model_dump()


@router.delete("/volumes/{full_name}", status_code=204)
def delete_volume(full_name: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    rt.catalog.delete_volume(p, full_name)


# ---------------------------------------------------------------- permissions
@router.get("/permissions/{securable_type}/{full_name}")
def get_permissions(
    securable_type: str, full_name: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)
):
    return {"privilege_assignments": [g.model_dump() for g in rt.catalog.list_grants(p, securable_type, full_name)]}


@router.post("/permissions/{securable_type}/{full_name}/share")
def share(
    securable_type: str,
    full_name: str,
    body: Share,
    p: Principal = Depends(current_principal),
    rt: Runtime = Depends(get_rt),
):
    """Grant everything someone needs to read (or change) this object, including USE CATALOG and USE SCHEMA."""
    grants = rt.catalog.share(p, securable_type, full_name, body.principal, body.write)
    return {"privilege_assignments": [g.model_dump() for g in grants]}


@router.patch("/permissions/{securable_type}/{full_name}")
def patch_permissions(
    securable_type: str,
    full_name: str,
    body: PermissionPatch,
    p: Principal = Depends(current_principal),
    rt: Runtime = Depends(get_rt),
):
    for ch in body.changes:
        if ch.add:
            rt.catalog.grant(p, securable_type, full_name, ch.principal, ch.add)
        if ch.remove:
            rt.catalog.revoke(p, securable_type, full_name, ch.principal, ch.remove)
    return {"privilege_assignments": [g.model_dump() for g in rt.catalog.list_grants(p, securable_type, full_name)]}


# ---------------------------------------------------------------- connections (secrets are never returned)
@router.get("/connection-types")
def connection_types():
    from ...connections.client import TYPE_INFO

    return {"types": [{"type": k, **v} for k, v in TYPE_INFO.items()]}


@router.get("/connections")
def list_connections(p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return {"connections": rt.connections.list(p)}


@router.post("/connections", status_code=201)
def create_connection(body: ConnectionCreate, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.connections.create(p, body.name, body.connection_type, body.options, body.password, body.comment)


@router.get("/connections/{name}")
def get_connection(name: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.connections.get(p, name)


@router.patch("/connections/{name}")
def update_connection(
    name: str, body: ConnectionUpdate, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)
):
    return rt.connections.update(p, name, body.options, body.password, body.comment, body.owner)


@router.delete("/connections/{name}", status_code=204)
def delete_connection(name: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    rt.connections.delete(p, name)


@router.post("/connections/{name}/test")
def test_connection(name: str, p: Principal = Depends(current_principal), rt: Runtime = Depends(get_rt)):
    return rt.connections.test(p, name)
