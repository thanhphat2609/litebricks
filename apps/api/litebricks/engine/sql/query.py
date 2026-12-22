"""Runs a checked query on DuckDB: a fresh, locked connection for each query, with a time limit."""

from __future__ import annotations

import threading

import duckdb
import pyarrow as pa
from sqlglot import exp

from ...catalog.models import Principal
from ...values import json_safe
from .results import Ctx, QueryResult, _Bound


class QueryRunner:
    def _connect(self, bound: _Bound) -> duckdb.DuckDBPyConnection:
        s = self.settings
        con = duckdb.connect(config={"threads": s.duckdb_threads, "memory_limit": s.duckdb_memory_limit})
        try:
            for alias, ds in bound.datasets.items():
                con.register(alias, ds)
            con.execute("SET python_enable_replacements=false")
            if bound.volume_dirs:
                dirs = ", ".join("'" + d.replace("'", "''") + "'" for d in sorted(set(bound.volume_dirs)))
                con.execute(f"SET allowed_directories=[{dirs}]")
            con.execute("SET enable_external_access=false")
            con.execute("SET autoinstall_known_extensions=false")
            con.execute("SET autoload_known_extensions=false")
            con.execute("SET lock_configuration=true")
        except Exception:
            con.close()
            raise
        return con

    def _with_timeout(self, con: duckdb.DuckDBPyConnection):
        timer = threading.Timer(self.settings.query_timeout_seconds, con.interrupt)
        timer.daemon = True
        timer.start()
        return timer

    def _run_bound(self, bound: _Bound, sql: str) -> list[tuple]:
        con = self._connect(bound)
        timer = self._with_timeout(con)
        try:
            return con.execute(sql).fetchall()
        finally:
            timer.cancel()
            con.close()

    def _arrow(self, bound: _Bound) -> pa.Table:
        sql = bound.tree.sql(dialect="duckdb")
        con = self._connect(bound)
        timer = self._with_timeout(con)
        try:
            return con.sql(sql).to_arrow_table()
        finally:
            timer.cancel()
            con.close()

    def _select(self, p: Principal, tree: exp.Expression, ctx: Ctx, limit: int | None) -> QueryResult:
        cap = self.settings.max_result_rows
        limit = cap if not limit else max(1, min(int(limit), cap))
        bound = self._bind_top(p, tree, ctx)
        ctx.sources = bound.sources
        sql = bound.tree.sql(dialect="duckdb")
        con = self._connect(bound)
        timer = self._with_timeout(con)
        try:
            if ctx.keep:
                ctx.result = con.sql(sql).to_arrow_table()
                con.register("__lb_result", ctx.result)
                sql = "SELECT * FROM __lb_result"
            cur = con.execute(sql)
            cols = [{"name": d[0], "type": str(d[1])} for d in (cur.description or [])]
            rows = cur.fetchmany(limit + 1)
        finally:
            timer.cancel()
            con.close()
        truncated = len(rows) > limit
        rows = [[json_safe(v) for v in r] for r in rows[:limit]]
        return QueryResult(columns=cols, rows=rows, row_count=len(rows), truncated=truncated, statement_type="SELECT")

    def _select_arrow(self, p: Principal, tree: exp.Expression, ctx: Ctx) -> tuple[pa.Table, list[str]]:
        bound = self._bind_top(p, tree, ctx)
        return self._arrow(bound), bound.sources
