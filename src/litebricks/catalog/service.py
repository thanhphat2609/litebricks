"""Unity-Catalog-style metadata service (catalogs, schemas, tables, volumes, grants, lineage, audit).

This layer owns *metadata and permissions only*. Reading/writing table data lives in
``litebricks.engine.tables``; it calls back into here for checks and registration.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..config import Settings, is_within, norm_ident
from ..storage import is_remote
from ..errors import (AlreadyExists, BadRequest, Conflict, InvalidName, NotFound, PermissionDenied,
                      Unauthenticated)
from .models import (ACCOUNT_USERS, CatalogInfo, GrantInfo, Principal, SchemaInfo, TableInfo,
                     VolumeInfo)
from .permissions import METASTORE_NAME, Evaluator, validate_grant
from .store import Metastore, utcnow

_PRINCIPAL_RE = re.compile(r"^[a-z0-9_.@+\-]{1,254}$")


def norm_principal(name: str) -> str:
    n = (name or "").strip().lower()
    if n == ACCOUNT_USERS:
        return n
    if not _PRINCIPAL_RE.match(n):
        raise InvalidName(f"Invalid principal name '{name}'")
    return n


def split_name(full_name: str, parts: int, what: str) -> list[str]:
    segs = [s for s in full_name.strip().split(".")]
    if len(segs) != parts:
        raise InvalidName(
            f"Expected a {parts}-level name for {what} (got '{full_name}'): "
            + ".".join(["catalog", "schema", "name"][:parts])
        )
    return [norm_ident(s, what) for s in segs]


class CatalogService:
    def __init__(self, settings: Settings, store: Metastore):
        self.settings = settings
        self.store = store

    # ------------------------------------------------------------------ principals
    def create_user(self, name: str, is_admin: bool = False, exist_ok: bool = False) -> Principal:
        return self._create_principal(name, "USER", is_admin, exist_ok)

    def create_group(self, name: str, exist_ok: bool = False) -> Principal:
        return self._create_principal(name, "GROUP", False, exist_ok)

    def _create_principal(self, name: str, kind: str, is_admin: bool, exist_ok: bool) -> Principal:
        n = norm_principal(name)
        if n == ACCOUNT_USERS:
            raise InvalidName(f"'{ACCOUNT_USERS}' is a reserved principal")
        try:
            self.store.execute(
                "INSERT INTO principals(name, kind, is_admin, created_at) VALUES (?,?,?,?)",
                (n, kind, int(is_admin), utcnow()),
            )
        except sqlite3.IntegrityError:
            if not exist_ok:
                raise AlreadyExists(f"Principal '{n}' already exists") from None
        return self.get_principal(n)

    def add_group_member(self, group: str, member: str) -> None:
        g, m = norm_principal(group), norm_principal(member)
        row = self.store.query_one("SELECT kind FROM principals WHERE name=?", (g,))
        if row is None or row["kind"] != "GROUP":
            raise NotFound(f"Group '{g}' does not exist")
        if self.store.query_one("SELECT 1 FROM principals WHERE name=?", (m,)) is None:
            raise NotFound(f"Principal '{m}' does not exist")
        if g == m:
            raise BadRequest("A group cannot contain itself")
        self.store.execute("INSERT OR IGNORE INTO group_members(group_name, member) VALUES (?,?)", (g, m))

    def get_principal(self, name: str) -> Principal:
        n = norm_principal(name)
        row = self.store.query_one("SELECT name, is_admin FROM principals WHERE name=?", (n,))
        if row is None:
            raise NotFound(f"Principal '{n}' does not exist")
        # transitive group membership
        groups: set[str] = set()
        frontier = {n}
        while frontier:
            marks = ",".join("?" * len(frontier))
            rows = self.store.query(
                f"SELECT group_name FROM group_members WHERE member IN ({marks})", sorted(frontier))
            frontier = {r["group_name"] for r in rows} - groups
            groups |= frontier
        return Principal(name=n, is_admin=bool(row["is_admin"]), groups=frozenset(groups))

    def list_principals(self) -> list[dict]:
        return [dict(r) for r in self.store.query(
            "SELECT name, kind, is_admin, created_at FROM principals ORDER BY name")]

    def _principal_exists(self, name: str) -> str:
        n = norm_principal(name)
        if n != ACCOUNT_USERS and self.store.query_one("SELECT 1 FROM principals WHERE name=?", (n,)) is None:
            raise NotFound(f"Principal '{n}' does not exist")
        return n

    def authz(self, p: Principal) -> Evaluator:
        return Evaluator(self.store, p)

    # ------------------------------------------------------------------ tokens (PATs)
    TOKEN_PREFIX = "lbt_"

    @staticmethod
    def _hash_token(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def create_token(self, actor: Principal, user: str, comment: str | None = None,
                     lifetime_seconds: int | None = None) -> str:
        """Mint a personal access token. Admins can mint for anyone; users only for themselves."""
        target = norm_principal(user)
        if not (actor.is_admin or actor.name == target):
            raise PermissionDenied("Only admins can create tokens for other users")
        row = self.store.query_one("SELECT kind FROM principals WHERE name=?", (target,))
        if row is None or row["kind"] != "USER":
            raise NotFound(f"User '{target}' does not exist")
        if lifetime_seconds is not None and lifetime_seconds <= 0:
            raise BadRequest("lifetime_seconds must be positive")
        token = self.TOKEN_PREFIX + secrets.token_urlsafe(32)
        expires = (datetime.now(timezone.utc) + timedelta(seconds=lifetime_seconds)).isoformat(timespec="seconds")             if lifetime_seconds else None
        self.store.execute(
            "INSERT INTO tokens(token_hash, principal, comment, created_at, expires_at) VALUES (?,?,?,?,?)",
            (self._hash_token(token), target, comment, utcnow(), expires))
        self.store.audit(actor.name, "CREATE_TOKEN", target)
        return token  # shown once; only the hash is stored

    def authenticate(self, token: str | None) -> Principal:
        if not token or not token.startswith(self.TOKEN_PREFIX):
            raise Unauthenticated("Missing or malformed access token")
        row = self.store.query_one("SELECT principal, expires_at FROM tokens WHERE token_hash=?",
                                   (self._hash_token(token),))
        if row is None:
            raise Unauthenticated("Invalid access token")
        if row["expires_at"] and datetime.fromisoformat(row["expires_at"]) < datetime.now(timezone.utc):
            raise Unauthenticated("Access token has expired")
        return self.get_principal(row["principal"])

    def list_tokens(self, actor: Principal) -> list[dict]:
        rows = self.store.query("SELECT principal, comment, created_at, expires_at, substr(token_hash,1,8) AS id "
                                "FROM tokens ORDER BY created_at DESC")
        return [dict(r) for r in rows if actor.is_admin or r["principal"] == actor.name]

    def revoke_token(self, actor: Principal, token_id: str) -> None:
        row = self.store.query_one("SELECT principal, token_hash FROM tokens WHERE substr(token_hash,1,8)=?", (token_id,))
        if row is None:
            raise NotFound("Token does not exist")
        if not (actor.is_admin or row["principal"] == actor.name):
            raise PermissionDenied("Cannot revoke another user's token")
        self.store.execute("DELETE FROM tokens WHERE token_hash=?", (row["token_hash"],))

    # ------------------------------------------------------------------ catalogs
    def create_catalog(self, p: Principal, name: str, comment: str | None = None,
                       if_not_exists: bool = False) -> CatalogInfo:
        n = norm_ident(name, "catalog name")
        self.authz(p).require("CREATE CATALOG", "METASTORE", METASTORE_NAME)
        now = utcnow()
        try:
            self.store.execute(
                "INSERT INTO catalogs(name, owner, comment, created_at, updated_at) VALUES (?,?,?,?,?)",
                (n, p.name, comment, now, now))
        except sqlite3.IntegrityError:
            if if_not_exists:
                return self._catalog(n)
            raise AlreadyExists(f"Catalog '{n}' already exists") from None
        (self.settings.catalogs_dir / n).mkdir(parents=True, exist_ok=True)
        self.store.audit(p.name, "CREATE_CATALOG", n)
        return self._catalog(n)

    def _catalog(self, name: str) -> CatalogInfo:
        row = self.store.query_one("SELECT * FROM catalogs WHERE name=?", (name,))
        if row is None:
            raise NotFound(f"Catalog '{name}' does not exist")
        return CatalogInfo(**dict(row))

    def get_catalog(self, p: Principal, name: str) -> CatalogInfo:
        n = norm_ident(name, "catalog name")
        self.authz(p).require("USE CATALOG", "CATALOG", n)
        return self._catalog(n)

    def list_catalogs(self, p: Principal) -> list[CatalogInfo]:
        ev = self.authz(p)
        rows = self.store.query("SELECT * FROM catalogs ORDER BY name")
        return [CatalogInfo(**dict(r)) for r in rows if ev.can_use_catalog(r["name"])]

    def update_catalog(self, p: Principal, name: str, comment: str | None = None,
                       owner: str | None = None) -> CatalogInfo:
        n = norm_ident(name, "catalog name")
        self.authz(p).require_manage("CATALOG", n)
        self._catalog(n)
        self._update("catalogs", "name = ?", (n,), comment, owner)
        self.store.audit(p.name, "UPDATE_CATALOG", n)
        return self._catalog(n)

    def delete_catalog(self, p: Principal, name: str, force: bool = False) -> None:
        n = norm_ident(name, "catalog name")
        self.authz(p).require_manage("CATALOG", n)
        self._catalog(n)
        if not force and self.store.query_one("SELECT 1 FROM schemas WHERE catalog=?", (n,)):
            raise Conflict(f"Catalog '{n}' is not empty; drop its schemas first or use force/CASCADE")
        volume_dirs = [Path(r["storage_location"]) for r in self.store.query(
            "SELECT storage_location FROM volumes WHERE catalog=? AND volume_type='MANAGED'", (n,))]
        self.store.execute("DELETE FROM catalogs WHERE name=?", (n,))
        self._drop_grants("CATALOG", n)
        self._rmtree(self.settings.catalogs_dir / n, self.settings.catalogs_dir)
        self.settings.storage.rm_namespace(n)
        for d in volume_dirs:
            self._rmtree(d, self.settings.volumes_dir)
        self.store.audit(p.name, "DELETE_CATALOG", n, detail={"force": force})

    # ------------------------------------------------------------------ schemas
    def create_schema(self, p: Principal, catalog: str, name: str, comment: str | None = None,
                      if_not_exists: bool = False) -> SchemaInfo:
        c, s = norm_ident(catalog, "catalog name"), norm_ident(name, "schema name")
        ev = self.authz(p)
        ev.require_usage(c)
        ev.require("CREATE SCHEMA", "CATALOG", c)
        self._catalog(c)
        now = utcnow()
        try:
            self.store.execute(
                "INSERT INTO schemas(catalog, name, owner, comment, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                (c, s, p.name, comment, now, now))
        except sqlite3.IntegrityError:
            if if_not_exists:
                return self._schema(c, s)
            raise AlreadyExists(f"Schema '{c}.{s}' already exists") from None
        (self.settings.catalogs_dir / c / s).mkdir(parents=True, exist_ok=True)
        self.store.audit(p.name, "CREATE_SCHEMA", f"{c}.{s}")
        return self._schema(c, s)

    def _schema(self, c: str, s: str) -> SchemaInfo:
        row = self.store.query_one("SELECT * FROM schemas WHERE catalog=? AND name=?", (c, s))
        if row is None:
            raise NotFound(f"Schema '{c}.{s}' does not exist")
        d = dict(row)
        return SchemaInfo(full_name=f"{c}.{s}", **d)

    def get_schema(self, p: Principal, full_name: str) -> SchemaInfo:
        c, s = split_name(full_name, 2, "schema")
        self.authz(p).require_usage(c, s)
        return self._schema(c, s)

    def list_schemas(self, p: Principal, catalog: str) -> list[SchemaInfo]:
        c = norm_ident(catalog, "catalog name")
        ev = self.authz(p)
        ev.require_usage(c)
        rows = self.store.query("SELECT * FROM schemas WHERE catalog=? ORDER BY name", (c,))
        return [SchemaInfo(full_name=f"{c}.{r['name']}", **dict(r)) for r in rows
                if ev.has("USE SCHEMA", "SCHEMA", f"{c}.{r['name']}")]

    def update_schema(self, p: Principal, full_name: str, comment: str | None = None,
                      owner: str | None = None) -> SchemaInfo:
        c, s = split_name(full_name, 2, "schema")
        self.authz(p).require_manage("SCHEMA", f"{c}.{s}")
        self._schema(c, s)
        self._update("schemas", "catalog = ? AND name = ?", (c, s), comment, owner)
        self.store.audit(p.name, "UPDATE_SCHEMA", f"{c}.{s}")
        return self._schema(c, s)

    def delete_schema(self, p: Principal, full_name: str, force: bool = False) -> None:
        c, s = split_name(full_name, 2, "schema")
        fn = f"{c}.{s}"
        self.authz(p).require_manage("SCHEMA", fn)
        self._schema(c, s)
        has_children = self.store.query_one(
            "SELECT 1 FROM tables WHERE catalog=? AND schema_name=? UNION ALL "
            "SELECT 1 FROM volumes WHERE catalog=? AND schema_name=?", (c, s, c, s))
        if has_children and not force:
            raise Conflict(f"Schema '{fn}' is not empty; drop its objects first or use force/CASCADE")
        vols = [Path(r["storage_location"]) for r in self.store.query(
            "SELECT storage_location FROM volumes WHERE catalog=? AND schema_name=? AND volume_type='MANAGED'",
            (c, s))]
        self.store.execute("DELETE FROM schemas WHERE catalog=? AND name=?", (c, s))
        self._drop_grants("SCHEMA", fn)
        self._rmtree(self.settings.catalogs_dir / c / s, self.settings.catalogs_dir)
        self.settings.storage.rm_namespace(c, s)
        for d in vols:
            self._rmtree(d, self.settings.volumes_dir)
        self.store.audit(p.name, "DELETE_SCHEMA", fn, detail={"force": force})

    # ------------------------------------------------------------------ tables
    def managed_table_path(self, catalog: str, schema: str, table: str) -> str:
        return self.settings.storage.table_location(catalog, schema, table)

    def register_table(self, p: Principal, full_name: str, table_type: str,
                       storage_location: str | None = None, view_definition: str | None = None,
                       comment: str | None = None, owner: str | None = None) -> TableInfo:
        """Insert metadata for a new table/view. Does NOT create data; see TableService."""
        c, s, t = split_name(full_name, 3, "table")
        ev = self.authz(p)
        ev.require_usage(c, s)
        ev.require("CREATE TABLE", "SCHEMA", f"{c}.{s}")
        self._schema(c, s)
        if table_type == "EXTERNAL":
            if not p.is_admin:
                raise PermissionDenied("Only admins can create external tables (they reference arbitrary paths)")
            if not storage_location:
                raise BadRequest("External tables need a storage_location")
            location = (storage_location if is_remote(storage_location)
                        else str(Path(storage_location).expanduser().resolve()))
        elif table_type == "MANAGED":
            location = self.managed_table_path(c, s, t)
        elif table_type == "VIEW":
            if not view_definition:
                raise BadRequest("Views need a view_definition")
            location = None
        else:
            raise BadRequest(f"Unknown table_type '{table_type}'")
        now = utcnow()
        try:
            self.store.execute(
                "INSERT INTO tables(catalog, schema_name, name, table_type, data_format, storage_location,"
                " view_definition, owner, comment, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (c, s, t, table_type, "DELTA" if table_type != "VIEW" else "VIEW", location,
                 view_definition, owner or p.name, comment, now, now))
        except sqlite3.IntegrityError:
            raise AlreadyExists(f"Table '{c}.{s}.{t}' already exists") from None
        self.store.audit(p.name, f"CREATE_{table_type}_TABLE" if table_type != "VIEW" else "CREATE_VIEW",
                         f"{c}.{s}.{t}")
        return self._table(c, s, t)

    def _table(self, c: str, s: str, t: str) -> TableInfo:
        row = self.store.query_one(
            "SELECT * FROM tables WHERE catalog=? AND schema_name=? AND name=?", (c, s, t))
        if row is None:
            raise NotFound(f"Table '{c}.{s}.{t}' does not exist")
        return TableInfo(full_name=f"{c}.{s}.{t}", **dict(row))

    def find_table(self, full_name: str) -> TableInfo:
        """UNCHECKED lookup for engine internals. Callers must have authorised already."""
        c, s, t = split_name(full_name, 3, "table")
        return self._table(c, s, t)

    def get_table(self, p: Principal, full_name: str) -> TableInfo:
        c, s, t = split_name(full_name, 3, "table")
        ev = self.authz(p)
        ev.require_usage(c, s)
        info = self._table(c, s, t)
        fn = info.full_name
        if not (ev.has("SELECT", "TABLE", fn) or ev.has("MODIFY", "TABLE", fn)):
            raise PermissionDenied(f"User '{p.name}' does not have SELECT on table '{fn}'")
        return info

    def list_tables(self, p: Principal, catalog: str, schema: str) -> list[TableInfo]:
        c, s = norm_ident(catalog, "catalog name"), norm_ident(schema, "schema name")
        ev = self.authz(p)
        ev.require_usage(c, s)
        rows = self.store.query(
            "SELECT * FROM tables WHERE catalog=? AND schema_name=? ORDER BY name", (c, s))
        out = []
        for r in rows:
            fn = f"{c}.{s}.{r['name']}"
            if ev.has("SELECT", "TABLE", fn) or ev.has("MODIFY", "TABLE", fn):
                out.append(TableInfo(full_name=fn, **dict(r)))
        return out

    def update_table(self, p: Principal, full_name: str, comment: str | None = None,
                     owner: str | None = None) -> TableInfo:
        c, s, t = split_name(full_name, 3, "table")
        fn = f"{c}.{s}.{t}"
        ev = self.authz(p)
        ev.require_usage(c, s)
        ev.require_manage("TABLE", fn)
        self._table(c, s, t)
        self._update("tables", "catalog = ? AND schema_name = ? AND name = ?", (c, s, t), comment, owner)
        self.store.audit(p.name, "UPDATE_TABLE", fn)
        return self._table(c, s, t)

    def unregister_table(self, p: Principal, full_name: str) -> TableInfo:
        """Remove metadata + grants. Returns the removed info so the caller can delete data."""
        c, s, t = split_name(full_name, 3, "table")
        fn = f"{c}.{s}.{t}"
        ev = self.authz(p)
        ev.require_usage(c, s)
        info = self._table(c, s, t)
        ev.require_manage("TABLE", fn)
        self.store.execute(
            "DELETE FROM tables WHERE catalog=? AND schema_name=? AND name=?", (c, s, t))
        self._drop_grants("TABLE", fn)
        self.store.audit(p.name, "DELETE_TABLE", fn)
        return info

    def touch_table(self, full_name: str) -> None:
        c, s, t = split_name(full_name, 3, "table")
        self.store.execute(
            "UPDATE tables SET updated_at=? WHERE catalog=? AND schema_name=? AND name=?",
            (utcnow(), c, s, t))

    # ------------------------------------------------------------------ volumes
    def create_volume(self, p: Principal, full_name: str, storage_location: str | None = None,
                      comment: str | None = None) -> VolumeInfo:
        c, s, v = split_name(full_name, 3, "volume")
        ev = self.authz(p)
        ev.require_usage(c, s)
        ev.require("CREATE VOLUME", "SCHEMA", f"{c}.{s}")
        self._schema(c, s)
        if storage_location:
            if not p.is_admin:
                raise PermissionDenied("Only admins can create external volumes")
            if is_remote(storage_location):
                raise BadRequest("External volumes on Azure storage are not supported; omit storage_location for a managed volume")
            vtype, location = "EXTERNAL", str(Path(storage_location).expanduser().resolve())
        else:
            vtype, location = "MANAGED", self.settings.storage.volume_location(c, s, v)
        now = utcnow()
        try:
            self.store.execute(
                "INSERT INTO volumes(catalog, schema_name, name, volume_type, storage_location, owner,"
                " comment, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (c, s, v, vtype, location, p.name, comment, now, now))
        except sqlite3.IntegrityError:
            raise AlreadyExists(f"Volume '{c}.{s}.{v}' already exists") from None
        if is_remote(location):
            self.settings.storage.fs("volumes").mkdirs(self.settings.storage.volume_relative(location))
        else:
            Path(location).mkdir(parents=True, exist_ok=True)
        self.store.audit(p.name, "CREATE_VOLUME", f"{c}.{s}.{v}")
        return self._volume(c, s, v)

    def _volume(self, c: str, s: str, v: str) -> VolumeInfo:
        row = self.store.query_one(
            "SELECT * FROM volumes WHERE catalog=? AND schema_name=? AND name=?", (c, s, v))
        if row is None:
            raise NotFound(f"Volume '{c}.{s}.{v}' does not exist")
        return VolumeInfo(full_name=f"{c}.{s}.{v}", **dict(row))

    def list_volumes(self, p: Principal, catalog: str, schema: str) -> list[VolumeInfo]:
        c, s = norm_ident(catalog, "catalog name"), norm_ident(schema, "schema name")
        ev = self.authz(p)
        ev.require_usage(c, s)
        rows = self.store.query(
            "SELECT * FROM volumes WHERE catalog=? AND schema_name=? ORDER BY name", (c, s))
        out = []
        for r in rows:
            fn = f"{c}.{s}.{r['name']}"
            if ev.has("READ VOLUME", "VOLUME", fn) or ev.has("WRITE VOLUME", "VOLUME", fn):
                out.append(VolumeInfo(full_name=fn, **dict(r)))
        return out

    def delete_volume(self, p: Principal, full_name: str) -> None:
        c, s, v = split_name(full_name, 3, "volume")
        fn = f"{c}.{s}.{v}"
        ev = self.authz(p)
        ev.require_usage(c, s)
        info = self._volume(c, s, v)
        ev.require_manage("VOLUME", fn)
        self.store.execute(
            "DELETE FROM volumes WHERE catalog=? AND schema_name=? AND name=?", (c, s, v))
        self._drop_grants("VOLUME", fn)
        if info.volume_type == "MANAGED":
            if is_remote(info.storage_location):
                self.settings.storage.rm_managed(info.storage_location)
            else:
                self._rmtree(Path(info.storage_location), self.settings.volumes_dir)
        self.store.audit(p.name, "DELETE_VOLUME", fn)

    def volume_target(self, p: Principal, volume_path: str, write: bool = False) -> tuple[VolumeInfo, str]:
        """The volume and the path inside it for ``/Volumes/<cat>/<schema>/<vol>/<rel>``, after a privilege check."""
        raw = volume_path.replace("\\", "/")
        m = re.match(r"^/Volumes/([^/]+)/([^/]+)/([^/]+)(?:/(.*))?$", raw, re.IGNORECASE)
        if not m:
            raise BadRequest(f"Not a volume path: '{volume_path}' (expected /Volumes/<catalog>/<schema>/<volume>/...)")
        c, s, v = (norm_ident(x, "volume path part") for x in m.group(1, 2, 3))
        rel = m.group(4) or ""
        fn = f"{c}.{s}.{v}"
        ev = self.authz(p)
        ev.require_usage(c, s)
        info = self._volume(c, s, v)
        ev.require("WRITE VOLUME" if write else "READ VOLUME", "VOLUME", fn)
        if ".." in rel.split("/"):
            raise PermissionDenied("Path escapes the volume root")
        return info, rel

    def resolve_volume_path(self, p: Principal, volume_path: str, write: bool = False) -> Path:
        """Map a ``/Volumes/...`` path to a real local path. Raises if it escapes the volume root."""
        info, rel = self.volume_target(p, volume_path, write)
        if is_remote(info.storage_location):   # blob volume: work on a local mirror (uploaded back after writes)
            return self.settings.storage.volume_local(info.storage_location, rel, write=write)
        root = Path(info.storage_location)
        target = (root / rel).resolve() if rel else root.resolve()
        if not is_within(target, root):
            raise PermissionDenied("Path escapes the volume root")
        return target

    # ------------------------------------------------------------------ grants
    def grant(self, p: Principal, stype: str, name: str, principal: str,
              privileges: list[str]) -> None:
        stype, fn = self._securable(stype, name)
        self.authz(p).require_manage(stype, fn)
        grantee = self._principal_exists(principal)
        privs = [validate_grant(stype, x) for x in privileges]
        now = utcnow()
        with self.store.tx() as conn:
            conn.executemany(
                "INSERT OR IGNORE INTO grants(securable_type, securable_name, principal, privilege,"
                " granted_by, granted_at) VALUES (?,?,?,?,?,?)",
                [(stype, fn, grantee, x, p.name, now) for x in privs])
        self.store.audit(p.name, "GRANT", fn, detail={"to": grantee, "privileges": privs})

    def share(self, p: Principal, stype: str, name: str, principal: str, write: bool = False) -> list[GrantInfo]:
        """Let someone read (or also change) a catalog, schema, table or volume: grants everything that needs in one step."""
        stype, fn = self._securable(stype, name)
        parts = fn.split(".")
        data = {"TABLE": ["SELECT"] + ["MODIFY"] * write,
                "VOLUME": ["READ VOLUME"] + ["WRITE VOLUME"] * write}
        both = data["TABLE"] + data["VOLUME"] + ["CREATE TABLE", "CREATE VOLUME"] * write
        steps = {"CATALOG": [("CATALOG", fn, ["USE CATALOG", "USE SCHEMA", *both])],
                 "SCHEMA": [("CATALOG", parts[0], ["USE CATALOG"]), ("SCHEMA", fn, ["USE SCHEMA", *both])]}
        if stype in data:
            steps[stype] = [("CATALOG", parts[0], ["USE CATALOG"]), ("SCHEMA", ".".join(parts[:2]), ["USE SCHEMA"]),
                            (stype, fn, data[stype])]
        if stype not in steps:
            raise BadRequest("Only catalogs, schemas, tables and volumes can be shared")
        grantee = self.get_principal(principal) if norm_principal(principal) != ACCOUNT_USERS else None
        if grantee and grantee.name == p.name:
            raise BadRequest("You already have access to your own data")
        for t, n, _ in steps[stype]:        # check all first, so a refusal leaves nothing half shared
            self.authz(p).require_manage(t, n)
        for t, n, privileges in steps[stype]:
            self.grant(p, t, n, principal, privileges)
        return self.list_grants(p, stype, fn)

    def revoke(self, p: Principal, stype: str, name: str, principal: str,
               privileges: list[str]) -> None:
        stype, fn = self._securable(stype, name)
        self.authz(p).require_manage(stype, fn)
        grantee = norm_principal(principal)
        privs = [validate_grant(stype, x) for x in privileges]
        with self.store.tx() as conn:
            conn.executemany(
                "DELETE FROM grants WHERE securable_type=? AND securable_name=? AND principal=? AND privilege=?",
                [(stype, fn, grantee, x) for x in privs])
        self.store.audit(p.name, "REVOKE", fn, detail={"from": grantee, "privileges": privs})

    def list_grants(self, p: Principal, stype: str, name: str) -> list[GrantInfo]:
        stype, fn = self._securable(stype, name)
        ev = self.authz(p)
        rows = self.store.query(
            "SELECT * FROM grants WHERE securable_type=? AND securable_name=? ORDER BY principal, privilege",
            (stype, fn))
        if not ev.can_manage(stype, fn):
            mine = p.names
            rows = [r for r in rows if r["principal"] in mine]
        return [GrantInfo(**dict(r)) for r in rows]

    def set_owner(self, p: Principal, stype: str, name: str, new_owner: str) -> None:
        stype, fn = self._securable(stype, name)
        self.authz(p).require_manage(stype, fn)
        owner = self._principal_exists(new_owner)
        table = {"CATALOG": ("catalogs", "name = ?"), "SCHEMA": ("schemas", "catalog = ? AND name = ?"),
                 "CONNECTION": ("connections", "name = ?"),
                 "TABLE": ("tables", "catalog = ? AND schema_name = ? AND name = ?"),
                 "VOLUME": ("volumes", "catalog = ? AND schema_name = ? AND name = ?")}.get(stype)
        if table is None:
            raise BadRequest("The metastore has no owner")
        self._update(table[0], table[1], tuple(fn.split(".")), None, owner)
        self.store.audit(p.name, "SET_OWNER", fn, detail={"owner": owner})

    def _connection_exists(self, name: str) -> None:
        if self.store.query_one("SELECT 1 FROM connections WHERE name=?", (name,)) is None:
            raise NotFound(f"Connection '{name}' does not exist")

    def _securable(self, stype: str, name: str) -> tuple[str, str]:
        stype = stype.strip().upper()
        if stype == "METASTORE":
            return stype, METASTORE_NAME
        parts = {"CATALOG": 1, "SCHEMA": 2, "TABLE": 3, "VOLUME": 3, "CONNECTION": 1}.get(stype)
        if parts is None:
            raise BadRequest(f"Unknown securable type '{stype}'")
        segs = split_name(name, parts, stype.lower()) if parts > 1 else [norm_ident(name, "catalog name")]
        fn = ".".join(segs)
        exists = {
            "CATALOG": lambda: self._catalog(segs[0]),
            "SCHEMA": lambda: self._schema(*segs),
            "TABLE": lambda: self._table(*segs),
            "VOLUME": lambda: self._volume(*segs),
            "CONNECTION": lambda: self._connection_exists(segs[0]),
        }[stype]
        exists()
        return stype, fn

    # ------------------------------------------------------------------ lineage / audit / history
    def get_lineage(self, p: Principal, full_name: str) -> dict:
        info = self.get_table(p, full_name)
        ev = self.authz(p)
        fn = info.full_name

        def visible(name: str) -> bool:
            try:
                if name.startswith("connection:"):          # an external database a job read from
                    return ev.has("USE CONNECTION", "CONNECTION", name[len("connection:"):])
                if name.startswith("volume:"):              # files in a volume
                    return ev.can_access("READ VOLUME", "VOLUME", name[len("volume:"):])
                return ev.can_access("SELECT", "TABLE", name)
            except Exception:
                return False

        def edges(this: str, other: str) -> list[dict]:
            """The other side of every edge, with the notebook cell that wrote it last (if this user may open that notebook)."""
            rows = self.store.query(
                f"SELECT {other} AS name, entity_type, path, cell, MAX(rowid) AS n FROM lineage"
                f" WHERE {this}=? AND {other} != '' GROUP BY {other}, entity_type ORDER BY name", (fn,))
            home = f"Users/{p.name}/"
            out = []
            for r in rows:
                show = r["path"] and (p.is_admin or r["path"].startswith(home))
                out.append({"name": r["name"], "entity_type": r["entity_type"],
                            "path": r["path"] if show else None, "cell": r["cell"] if show else None})
            return out
        return {
            "table": fn,
            "upstream": [r for r in edges("target", "source") if visible(r["name"])],
            "downstream": [r for r in edges("source", "target") if visible(r["name"])],
        }

    def list_audit(self, p: Principal, limit: int = 200) -> list[dict]:
        if not p.is_admin:
            raise PermissionDenied("Only admins can read the audit log")
        return [dict(r) for r in self.store.query(
            "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (max(1, min(limit, 5000)),))]

    def list_query_history(self, p: Principal, limit: int = 100) -> list[dict]:
        limit = max(1, min(limit, 1000))
        if p.is_admin:
            rows = self.store.query("SELECT * FROM query_history ORDER BY started_at DESC LIMIT ?", (limit,))
        else:
            rows = self.store.query(
                "SELECT * FROM query_history WHERE principal=? ORDER BY started_at DESC LIMIT ?",
                (p.name, limit))
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ internals
    def _update(self, table: str, where: str, key: tuple, comment: str | None, owner: str | None) -> None:
        sets, vals = ["updated_at = ?"], [utcnow()]
        if comment is not None:
            sets.append("comment = ?")
            vals.append(comment)
        if owner is not None:
            sets.append("owner = ?")
            vals.append(self._principal_exists(owner))
        self.store.execute(f"UPDATE {table} SET {', '.join(sets)} WHERE {where}", (*vals, *key))

    def drop_grants(self, stype: str, full_name: str) -> None:
        self._drop_grants(stype, full_name)

    def _drop_grants(self, stype: str, full_name: str) -> None:
        prefix = full_name + "."
        self.store.execute(
            "DELETE FROM grants WHERE (securable_type=? AND securable_name=?) "
            "OR substr(securable_name, 1, ?) = ?",
            (stype, full_name, len(prefix), prefix))

    @staticmethod
    def _rmtree(path: Path, allowed_root: Path) -> None:
        """Delete a directory only if it lies strictly inside the allowed root."""
        if path.exists() and is_within(path, allowed_root) and path.resolve() != allowed_root.resolve():
            shutil.rmtree(path, ignore_errors=True)
