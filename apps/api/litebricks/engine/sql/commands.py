"""USE, DESCRIBE, OPTIMIZE, VACUUM and the other commands about one table."""

from __future__ import annotations

import re

from ...catalog.models import Principal
from ...config import norm_ident
from ...errors import BadRequest, UnsupportedSql
from ...values import json_safe
from .results import Ctx, QueryResult
from .text import CMD, _name, _sqlstr, _unq


class TableCommands:
    def _try_command(self, p: Principal, stmt: str, ctx: Ctx) -> QueryResult | None:
        flat = re.sub(r"\s+", " ", stmt)
        for key, rx in CMD.items():
            # whitespace is flattened for matching, except CREATE CONNECTION whose quoted password must stay byte-exact
            m = rx.match(stmt if key == "create_connection" else flat)
            if m:
                return getattr(self, f"_cmd_{key}")(p, ctx, *m.groups())
        return None

    @staticmethod
    def _table_result(
        cols: list[tuple[str, str]], rows: list[list], stype: str, message: str | None = None
    ) -> QueryResult:
        return QueryResult(
            columns=[{"name": n, "type": t} for n, t in cols],
            rows=[[json_safe(v) for v in r] for r in rows],
            row_count=len(rows),
            statement_type=stype,
            message=message,
        )

    def _cmd_use(self, p, ctx, kind, name):
        parts = [norm_ident(x, "name") for x in _name(name).split(".")]
        kind = (kind or "").upper()
        if kind == "CATALOG":
            self.catalog.get_catalog(p, parts[0])
            ctx.catalog, ctx.schema = parts[0], None
        else:
            if len(parts) == 2:
                c, s = parts
            elif len(parts) == 1 and ctx.catalog:
                c, s = ctx.catalog, parts[0]
            else:
                raise BadRequest("USE SCHEMA needs catalog.schema (or set USE CATALOG first)")
            self.catalog.get_schema(p, f"{c}.{s}")
            ctx.catalog, ctx.schema = c, s
        return QueryResult(
            statement_type="USE", message=f"Using {ctx.catalog}" + (f".{ctx.schema}" if ctx.schema else "")
        )

    def _cmd_describe(self, p, ctx, mode, name):
        fn = self._qualify(name, ctx, 3, "table")
        mode = (mode or "").upper()
        if mode == "HISTORY":
            rows = [
                [h["version"], h["timestamp"], h["operation"], h["parameters"], h["metrics"]]
                for h in self.tables.history(p, fn)
            ]
            return self._table_result(
                [
                    ("version", "BIGINT"),
                    ("timestamp", "VARCHAR"),
                    ("operation", "VARCHAR"),
                    ("operationParameters", "JSON"),
                    ("operationMetrics", "JSON"),
                ],
                rows,
                "DESCRIBE",
            )
        d = self.tables.describe(p, fn)
        if mode == "DETAIL":
            keys = [
                "full_name",
                "table_type",
                "data_format",
                "storage_location",
                "owner",
                "comment",
                "created_at",
                "updated_at",
                "version",
                "num_files",
                "size_bytes",
                "partition_columns",
            ]
            return self._table_result([(k, "VARCHAR") for k in keys], [[d.get(k) for k in keys]], "DESCRIBE")
        if d["table_type"] == "VIEW":
            res = self._select(p, self._parse(f"SELECT * FROM {fn} LIMIT 0"), ctx, 0)
            cols = [{"name": c["name"], "type": c["type"], "nullable": True} for c in res.columns]
        else:
            cols = d["columns"]
        rows = [[c["name"], c["type"], c["nullable"]] for c in cols]
        if mode == "EXTENDED":
            rows += [["", "", None], ["# Detailed Table Information", "", None]]
            rows += [
                [k, str(d.get(k)), None]
                for k in ("full_name", "table_type", "owner", "storage_location", "created_at", "version", "comment")
            ]
        return self._table_result(
            [("col_name", "VARCHAR"), ("data_type", "VARCHAR"), ("nullable", "BOOLEAN")], rows, "DESCRIBE"
        )

    def _cmd_optimize(self, p, ctx, name):
        fn = self._qualify(name, ctx, 3, "table")
        m = self.tables.optimize(p, fn)
        before, after = m["files_removed"], m["files_added"]
        done = f"{before} small files became {after}" if before else "its files already have a good size"
        return QueryResult(statement_type="OPTIMIZE", message=f"Optimized {fn}: {done}")

    def _cmd_vacuum(self, p, ctx, name, hours, dry):
        fn = self._qualify(name, ctx, 3, "table")
        r = self.tables.vacuum(p, fn, retention_hours=int(hours) if hours else 168, dry_run=bool(dry))
        return QueryResult(
            statement_type="VACUUM", message=f"{'Would delete' if dry else 'Deleted'} {r['files']} file(s) from {fn}"
        )

    def _cmd_restore(self, p, ctx, name, by_version, _by_time, value):
        fn = self._qualify(name, ctx, 3, "table")
        v: int | str = int(value) if by_version else _sqlstr(value[1:-1])
        r = self.tables.restore(p, fn, v)
        return QueryResult(statement_type="RESTORE", message=f"Restored {fn} (now at version {r['version']})")

    def _cmd_truncate(self, p, ctx, name):
        fn = self._qualify(name, ctx, 3, "table")
        r = self.tables.delete_where(p, fn, None)
        return QueryResult(statement_type="TRUNCATE", rows_affected=r["rows"], message=f"Truncated {fn}")

    def _cmd_comment_on(self, p, ctx, stype, name, text):
        st, fn = self._securable_name(stype, name, None, ctx)
        text = _sqlstr(text)
        {
            "CATALOG": lambda: self.catalog.update_catalog(p, fn, comment=text),
            "SCHEMA": lambda: self.catalog.update_schema(p, fn, comment=text),
            "TABLE": lambda: self.catalog.update_table(p, fn, comment=text),
            "CONNECTION": lambda: self.rt.connections.update(p, fn, comment=text),
            "VOLUME": lambda: (_ for _ in ()).throw(UnsupportedSql("COMMENT ON VOLUME is not supported")),
        }[st]()
        return QueryResult(statement_type="COMMENT", message=f"Comment set on {st.lower()} {fn}")

    def _cmd_alter_owner(self, p, ctx, stype, name, owner):
        st, fn = self._securable_name(stype, name, None, ctx)
        self.catalog.set_owner(p, st, fn, _unq(owner))
        return QueryResult(statement_type="ALTER", message=f"Owner of {st.lower()} {fn} set to {_unq(owner)}")
