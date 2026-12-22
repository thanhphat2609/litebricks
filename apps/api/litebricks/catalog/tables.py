"""The records of tables and views. Their data is read and written in ``engine/tables.py``."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from ..config import norm_ident
from ..errors import AlreadyExists, BadRequest, NotFound, PermissionDenied
from ..storage import is_remote
from .models import Principal, TableInfo
from .names import split_name
from .store import utcnow


class Tables:
    def managed_table_path(self, catalog: str, schema: str, table: str) -> str:
        return self.settings.storage.table_location(catalog, schema, table)

    def register_table(
        self,
        p: Principal,
        full_name: str,
        table_type: str,
        storage_location: str | None = None,
        view_definition: str | None = None,
        comment: str | None = None,
        owner: str | None = None,
    ) -> TableInfo:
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
            location = (
                storage_location if is_remote(storage_location) else str(Path(storage_location).expanduser().resolve())
            )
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
                (
                    c,
                    s,
                    t,
                    table_type,
                    "DELTA" if table_type != "VIEW" else "VIEW",
                    location,
                    view_definition,
                    owner or p.name,
                    comment,
                    now,
                    now,
                ),
            )
        except sqlite3.IntegrityError:
            raise AlreadyExists(f"Table '{c}.{s}.{t}' already exists") from None
        self.store.audit(
            p.name, f"CREATE_{table_type}_TABLE" if table_type != "VIEW" else "CREATE_VIEW", f"{c}.{s}.{t}"
        )
        return self._table(c, s, t)

    def _table(self, c: str, s: str, t: str) -> TableInfo:
        row = self.store.query_one("SELECT * FROM tables WHERE catalog=? AND schema_name=? AND name=?", (c, s, t))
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
        rows = self.store.query("SELECT * FROM tables WHERE catalog=? AND schema_name=? ORDER BY name", (c, s))
        out = []
        for r in rows:
            fn = f"{c}.{s}.{r['name']}"
            if ev.has("SELECT", "TABLE", fn) or ev.has("MODIFY", "TABLE", fn):
                out.append(TableInfo(full_name=fn, **dict(r)))
        return out

    def update_table(
        self, p: Principal, full_name: str, comment: str | None = None, owner: str | None = None
    ) -> TableInfo:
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
        self.store.execute("DELETE FROM tables WHERE catalog=? AND schema_name=? AND name=?", (c, s, t))
        self._drop_grants("TABLE", fn)
        self.store.audit(p.name, "DELETE_TABLE", fn)
        return info

    def touch_table(self, full_name: str) -> None:
        c, s, t = split_name(full_name, 3, "table")
        self.store.execute(
            "UPDATE tables SET updated_at=? WHERE catalog=? AND schema_name=? AND name=?", (utcnow(), c, s, t)
        )
