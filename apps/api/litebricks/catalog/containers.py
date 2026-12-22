"""Catalogs and schemas."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from ..config import norm_ident
from ..errors import AlreadyExists, Conflict, NotFound
from .models import CatalogInfo, Principal, SchemaInfo
from .names import split_name
from .permissions import METASTORE_NAME
from .store import utcnow


class Containers:
    def create_catalog(
        self, p: Principal, name: str, comment: str | None = None, if_not_exists: bool = False
    ) -> CatalogInfo:
        n = norm_ident(name, "catalog name")
        self.authz(p).require("CREATE CATALOG", "METASTORE", METASTORE_NAME)
        now = utcnow()
        try:
            self.store.execute(
                "INSERT INTO catalogs(name, owner, comment, created_at, updated_at) VALUES (?,?,?,?,?)",
                (n, p.name, comment, now, now),
            )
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

    def update_catalog(
        self, p: Principal, name: str, comment: str | None = None, owner: str | None = None
    ) -> CatalogInfo:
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
        volume_dirs = [
            Path(r["storage_location"])
            for r in self.store.query(
                "SELECT storage_location FROM volumes WHERE catalog=? AND volume_type='MANAGED'", (n,)
            )
        ]
        self.store.execute("DELETE FROM catalogs WHERE name=?", (n,))
        self._drop_grants("CATALOG", n)
        self._rmtree(self.settings.catalogs_dir / n, self.settings.catalogs_dir)
        self.settings.storage.rm_namespace(n)
        for d in volume_dirs:
            self._rmtree(d, self.settings.volumes_dir)
        self.store.audit(p.name, "DELETE_CATALOG", n, detail={"force": force})

    def create_schema(
        self, p: Principal, catalog: str, name: str, comment: str | None = None, if_not_exists: bool = False
    ) -> SchemaInfo:
        c, s = norm_ident(catalog, "catalog name"), norm_ident(name, "schema name")
        ev = self.authz(p)
        ev.require_usage(c)
        ev.require("CREATE SCHEMA", "CATALOG", c)
        self._catalog(c)
        now = utcnow()
        try:
            self.store.execute(
                "INSERT INTO schemas(catalog, name, owner, comment, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                (c, s, p.name, comment, now, now),
            )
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
        return [
            SchemaInfo(full_name=f"{c}.{r['name']}", **dict(r))
            for r in rows
            if ev.has("USE SCHEMA", "SCHEMA", f"{c}.{r['name']}")
        ]

    def update_schema(
        self, p: Principal, full_name: str, comment: str | None = None, owner: str | None = None
    ) -> SchemaInfo:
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
            "SELECT 1 FROM volumes WHERE catalog=? AND schema_name=?",
            (c, s, c, s),
        )
        if has_children and not force:
            raise Conflict(f"Schema '{fn}' is not empty; drop its objects first or use force/CASCADE")
        vols = [
            Path(r["storage_location"])
            for r in self.store.query(
                "SELECT storage_location FROM volumes WHERE catalog=? AND schema_name=? AND volume_type='MANAGED'",
                (c, s),
            )
        ]
        self.store.execute("DELETE FROM schemas WHERE catalog=? AND name=?", (c, s))
        self._drop_grants("SCHEMA", fn)
        self._rmtree(self.settings.catalogs_dir / c / s, self.settings.catalogs_dir)
        self.settings.storage.rm_namespace(c, s)
        for d in vols:
            self._rmtree(d, self.settings.volumes_dir)
        self.store.audit(p.name, "DELETE_SCHEMA", fn, detail={"force": force})
