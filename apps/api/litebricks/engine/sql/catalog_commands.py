"""SHOW, CREATE and DROP of catalogs, schemas, volumes and connections, and GRANT / REVOKE."""

from __future__ import annotations

import re

from ...config import norm_ident
from ...errors import BadRequest, NotFound
from .results import QueryResult
from .text import _name, _sqlstr, _unq


class CatalogCommands:
    @staticmethod
    def _parse_options(text: str) -> dict[str, str]:
        """Parse ``host 'h', port '3306', password 'it''s'`` (also ``key = 'v'`` and bare numbers/booleans)."""
        pair = re.compile(r"\s*(\w+)\s*(?:=\s*)?(?:'((?:[^']|'')*)'|(\d+|true|false))\s*(?:,|$)", re.IGNORECASE)
        out, pos = {}, 0
        text = text.strip()
        while pos < len(text):
            m = pair.match(text, pos)
            if not m:
                raise BadRequest("Malformed OPTIONS list; expected: key 'value', key 'value', ...")
            val = m.group(2).replace("''", "'") if m.group(2) is not None else m.group(3)
            out[m.group(1).lower()] = val
            pos = m.end()
        return out

    def _cmd_create_connection(self, p, ctx, ine, name, ctype, comment, opts):
        o = self._parse_options(opts)
        password = o.pop("password", None)
        self.rt.connections.create(
            p, _name(name), ctype.lower(), o, password, _sqlstr(comment), if_not_exists=bool(ine)
        )
        return QueryResult(statement_type="CREATE_CONNECTION", message=f"Connection {_name(name).lower()} created")

    def _cmd_show_connections(self, p, ctx):
        rows = [
            [
                c["name"],
                c["connection_type"],
                c["options"].get("host") or c["options"].get("path"),
                c["options"].get("database"),
                c["owner"],
                c["comment"],
            ]
            for c in self.rt.connections.list(p)
        ]
        return self._table_result(
            [
                ("name", "VARCHAR"),
                ("connection_type", "VARCHAR"),
                ("host", "VARCHAR"),
                ("database", "VARCHAR"),
                ("owner", "VARCHAR"),
                ("comment", "VARCHAR"),
            ],
            rows,
            "SHOW",
        )

    def _cmd_drop_connection(self, p, ctx, ife, name):
        try:
            self.rt.connections.delete(p, _name(name))
        except NotFound:
            if ife:
                return QueryResult(statement_type="DROP_CONNECTION", message="Nothing to drop")
            raise
        return QueryResult(statement_type="DROP_CONNECTION", message=f"Connection {_name(name).lower()} dropped")

    def _cmd_show_catalogs(self, p, ctx):
        rows = [[c.name, c.owner, c.comment] for c in self.catalog.list_catalogs(p)]
        return self._table_result([("catalog", "VARCHAR"), ("owner", "VARCHAR"), ("comment", "VARCHAR")], rows, "SHOW")

    def _cmd_show_schemas(self, p, ctx, scope):
        c = self._qualify(scope, ctx, 1, "catalog") if scope else ctx.catalog
        if not c:
            raise BadRequest("SHOW SCHEMAS needs IN <catalog> or a current catalog")
        rows = [[s.name, s.owner, s.comment] for s in self.catalog.list_schemas(p, c)]
        return self._table_result([("schema", "VARCHAR"), ("owner", "VARCHAR"), ("comment", "VARCHAR")], rows, "SHOW")

    def _scope2(self, scope, ctx) -> tuple[str, str]:
        if scope:
            parts = [norm_ident(x, "name") for x in _name(scope).split(".")]
            if len(parts) == 2:
                return parts[0], parts[1]
            if len(parts) == 1 and ctx.catalog:
                return ctx.catalog, parts[0]
            raise BadRequest("Expected catalog.schema")
        if not (ctx.catalog and ctx.schema):
            raise BadRequest("No current schema: use IN <catalog>.<schema> or USE SCHEMA first")
        return ctx.catalog, ctx.schema

    def _cmd_show_tables(self, p, ctx, scope):
        c, s = self._scope2(scope, ctx)
        rows = [[t.catalog, t.schema_name, t.name, t.table_type] for t in self.catalog.list_tables(p, c, s)]
        return self._table_result(
            [("catalog", "VARCHAR"), ("schema", "VARCHAR"), ("table_name", "VARCHAR"), ("table_type", "VARCHAR")],
            rows,
            "SHOW",
        )

    def _cmd_show_volumes(self, p, ctx, scope):
        c, s = self._scope2(scope, ctx)
        rows = [[v.catalog, v.schema_name, v.name, v.volume_type] for v in self.catalog.list_volumes(p, c, s)]
        return self._table_result(
            [("catalog", "VARCHAR"), ("schema", "VARCHAR"), ("volume_name", "VARCHAR"), ("volume_type", "VARCHAR")],
            rows,
            "SHOW",
        )

    def _cmd_show_grants(self, p, ctx, stype, name, meta):
        if meta:
            stype, name = "METASTORE", "metastore"
        else:
            levels = {"CATALOG": 1, "SCHEMA": 2, "TABLE": 3, "VOLUME": 3, "CONNECTION": 1}[stype.upper()]
            name = self._qualify(name, ctx, levels, stype.lower())
        rows = [
            [g.principal, g.privilege, g.securable_type, g.securable_name, g.granted_by]
            for g in self.catalog.list_grants(p, stype, name)
        ]
        return self._table_result(
            [
                ("principal", "VARCHAR"),
                ("privilege", "VARCHAR"),
                ("object_type", "VARCHAR"),
                ("object_key", "VARCHAR"),
                ("granted_by", "VARCHAR"),
            ],
            rows,
            "SHOW",
        )

    def _cmd_create_catalog(self, p, ctx, ine, name, comment):
        info = self.catalog.create_catalog(p, _name(name), _sqlstr(comment), if_not_exists=bool(ine))
        return QueryResult(statement_type="CREATE_CATALOG", message=f"Catalog {info.name} created")

    def _cmd_create_schema(self, p, ctx, ine, name, comment):
        full = self._qualify(name, ctx, 2, "schema")
        c, s = full.split(".")
        self.catalog.create_schema(p, c, s, _sqlstr(comment), if_not_exists=bool(ine))
        return QueryResult(statement_type="CREATE_SCHEMA", message=f"Schema {full} created")

    def _cmd_create_volume(self, p, ctx, ine, name, comment):
        full = self._qualify(name, ctx, 3, "volume")
        if ine and self.store.query_one(
            "SELECT 1 FROM volumes WHERE catalog=? AND schema_name=? AND name=?", tuple(full.split("."))
        ):
            return QueryResult(statement_type="CREATE_VOLUME", message=f"Volume {full} already exists")
        self.catalog.create_volume(p, full, comment=_sqlstr(comment))
        return QueryResult(statement_type="CREATE_VOLUME", message=f"Volume {full} created")

    def _cmd_drop_container(self, p, ctx, kind, ife, name, cascade):
        kind = kind.upper()
        try:
            if kind == "CATALOG":
                full = self._qualify(name, ctx, 1, "catalog")
                self.catalog.delete_catalog(p, full, force=bool(cascade))
            elif kind in ("SCHEMA", "DATABASE"):
                full = self._qualify(name, ctx, 2, "schema")
                self.catalog.delete_schema(p, full, force=bool(cascade))
            else:
                full = self._qualify(name, ctx, 3, "volume")
                self.catalog.delete_volume(p, full)
        except NotFound:
            if ife:
                return QueryResult(statement_type="DROP", message="Nothing to drop")
            raise
        return QueryResult(statement_type=f"DROP_{kind}", message=f"{kind.title()} {full} dropped")

    def _securable_name(self, stype, name, meta, ctx) -> tuple[str, str]:
        if meta:
            return "METASTORE", "metastore"
        levels = {"CATALOG": 1, "SCHEMA": 2, "TABLE": 3, "VOLUME": 3, "CONNECTION": 1}[stype.upper()]
        return stype.upper(), self._qualify(name, ctx, levels, stype.lower())

    @staticmethod
    def _principals(text: str) -> list[str]:
        return [_unq(x) for x in re.split(r"\s*,\s*", text.strip()) if x.strip()]

    def _cmd_grant(self, p, ctx, privs, stype, name, meta, to):
        st, fn = self._securable_name(stype, name, meta, ctx)
        plist = [x for x in re.split(r"\s*,\s*", privs.strip()) if x]
        for who in self._principals(to):
            self.catalog.grant(p, st, fn, who, plist)
        return QueryResult(statement_type="GRANT", message=f"Granted {', '.join(plist)} on {st.lower()} {fn}")

    def _cmd_revoke(self, p, ctx, privs, stype, name, meta, frm):
        st, fn = self._securable_name(stype, name, meta, ctx)
        plist = [x for x in re.split(r"\s*,\s*", privs.strip()) if x]
        for who in self._principals(frm):
            self.catalog.revoke(p, st, fn, who, plist)
        return QueryResult(statement_type="REVOKE", message=f"Revoked {', '.join(plist)} on {st.lower()} {fn}")
