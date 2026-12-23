"""SQL engine: DuckDB for compute, sqlglot for analysis, the catalog for names and permissions.

Pipeline for every statement
----------------------------
1. Split on ``;`` (quote/comment aware).
2. Unity-Catalog-style commands (``SHOW CATALOGS``, ``GRANT``, ``USE`` ...) are matched by regex.
3. Everything else is parsed with sqlglot (DuckDB dialect) and dispatched by statement type;
   unknown types are rejected rather than passed through to DuckDB.
4. Table references are resolved to ``catalog.schema.table``, privilege-checked, and rewritten to
   internal aliases backed by lazy Arrow datasets over Delta. Views are expanded with definer rights.
5. DuckDB runs in a fresh in-memory connection with external access disabled and configuration locked,
   except for the specific ``/Volumes/...`` directories the caller is allowed to read.
"""

from __future__ import annotations

import time
import uuid
from typing import TYPE_CHECKING

import duckdb
import pyarrow as pa
from sqlglot import exp
from sqlglot.errors import SqlglotError

from ...catalog.models import Principal
from ...catalog.store import utcnow
from ...config import norm_ident
from ...errors import BadRequest, LiteBricksError, PermissionDenied, UnsupportedSql, sql_error
from ..merge import merge
from ..volume_copy import copy_to_volume
from .binder import Binder
from .catalog_commands import CatalogCommands
from .commands import TableCommands
from .ddl import Ddl
from .dml import Dml
from .query import QueryRunner
from .results import Ctx, QueryResult
from .stop import Stopped, Stops
from .text import _is_connection_ddl, redact_secrets, split_statements

if TYPE_CHECKING:
    from ...runtime import Runtime


class SqlService(Binder, QueryRunner, Ddl, Dml, TableCommands, CatalogCommands):
    def __init__(self, rt: Runtime):
        self.rt = rt
        self.catalog = rt.catalog
        self.store = rt.store
        self.tables = rt.tables
        self.settings = rt.settings
        self.stops = Stops()

    def execute(
        self,
        p: Principal,
        sql: str,
        catalog: str | None = None,
        schema: str | None = None,
        limit: int | None = None,
        entity_type: str = "SQL",
        entity_id: str | None = None,
        record: bool = True,
        ctx: Ctx | None = None,
        stop_id: str | None = None,
    ) -> QueryResult:
        """Run one or more statements; returns the result of the last one, with the others in ``earlier``.

        ``ctx`` keeps USE and frames between calls. ``stops.stop(user, stop_id)`` ends it early.
        """
        qid = uuid.uuid4().hex
        started = time.perf_counter()
        started_at = utcnow()
        if ctx is None:
            ctx = Ctx(catalog and norm_ident(catalog, "catalog"), schema and norm_ident(schema, "schema"))
        status, error, result = "FINISHED", None, None
        try:
            statements = split_statements(sql)
            if not statements:
                raise BadRequest("Empty SQL statement")
            with self.stops.watch(p.name, stop_id):
                for st in statements:
                    self.stops.check()
                    ctx.result, ctx.sources = None, []
                    before, begun = result, time.perf_counter()
                    result = self._run_statement(p, st, ctx, limit, qid, entity_type, entity_id)
                    result.duration_ms = int((time.perf_counter() - begun) * 1000)
                    if before is not None:
                        result.earlier, before.earlier = [*before.earlier, before], []
            result.session = {"catalog": ctx.catalog, "schema": ctx.schema}
            return result
        except Exception as e:
            status, error = "CANCELED" if isinstance(e, Stopped) else "FAILED", str(e)
            wrapped = self._wrap(e)
            if wrapped is e:
                raise
            raise wrapped from (None if isinstance(e, LiteBricksError) else e)
        finally:
            ms = int((time.perf_counter() - started) * 1000)
            if result is not None:
                result.query_id = qid
            if record:
                try:
                    stmt_text, err_text = (
                        (redact_secrets(sql), redact_secrets(error)) if _is_connection_ddl(sql) else (sql, error)
                    )
                    self.store.execute(
                        "INSERT INTO query_history(id, principal, statement, status, error, row_count,"
                        " duration_ms, started_at) VALUES (?,?,?,?,?,?,?,?)",
                        (
                            qid,
                            p.name,
                            stmt_text[:20000],
                            status,
                            err_text,
                            result.row_count if result else None,
                            ms,
                            started_at,
                        ),
                    )
                except Exception:  # history must never break a query
                    pass

    def query_arrow(
        self,
        p: Principal,
        sql: str,
        catalog: str | None = None,
        schema: str | None = None,
        sources_out: list | None = None,
    ) -> pa.Table:
        """Run a single read-only query and return the full result as Arrow (used by the SDK)."""
        ctx = Ctx(catalog and norm_ident(catalog, "catalog"), schema and norm_ident(schema, "schema"))
        statements = split_statements(sql)
        if len(statements) != 1:
            raise BadRequest("query_arrow expects exactly one statement")
        tree = self._parse(statements[0])
        if not isinstance(tree, (exp.Query, exp.Values)):
            raise BadRequest(
                "lb.sql() returns data, so it needs a SELECT/WITH/VALUES query; use lb.execute() for DDL/DML"
            )
        try:
            bound = self._bind_top(p, tree, ctx)
            if sources_out is not None:
                sources_out.extend(bound.sources)
            return self._arrow(bound)
        except Exception as e:
            wrapped = self._wrap(e)
            if wrapped is e:
                raise
            raise wrapped from (None if isinstance(e, LiteBricksError) else e)

    @staticmethod
    def _wrap(e: Exception) -> Exception:
        if isinstance(e, LiteBricksError):
            return e
        if isinstance(e, duckdb.InterruptException):
            return BadRequest("Query cancelled: exceeded the time limit")
        if isinstance(e, duckdb.PermissionException):
            return PermissionDenied(f"Access denied by the SQL sandbox: {e}")
        if isinstance(e, duckdb.Error):
            return sql_error(str(e))
        if isinstance(e, (SqlglotError, pa.ArrowInvalid, pa.ArrowNotImplementedError)):
            return BadRequest(f"SQL error: {e}")
        return e

    def _run_statement(
        self, p: Principal, stmt: str, ctx: Ctx, limit: int | None, qid: str, entity_type: str, entity_id: str | None
    ) -> QueryResult:
        stmt = stmt.strip().rstrip(";").strip()
        res = self._try_command(p, stmt, ctx)
        if res is not None:
            return res
        tree = self._parse(stmt)
        if isinstance(tree, (exp.Query, exp.Values)):
            return self._select(p, tree, ctx, limit)
        if isinstance(tree, exp.Create):
            return self._create(p, tree, ctx, qid, entity_type, entity_id)
        if isinstance(tree, exp.Insert):
            return self._insert(p, tree, ctx, qid, entity_type, entity_id)
        if isinstance(tree, exp.Delete):
            return self._delete(p, tree, ctx)
        if isinstance(tree, exp.Update):
            return self._update(p, tree, ctx)
        if isinstance(tree, exp.Drop):
            return self._drop(p, tree, ctx)
        if isinstance(tree, exp.Merge):
            return merge(self, p, tree, ctx, entity_type, entity_id or qid)
        if isinstance(tree, exp.Copy):
            return copy_to_volume(self, p, tree, ctx, entity_type, entity_id or qid)
        raise UnsupportedSql(
            f"Unsupported statement type '{type(tree).__name__}'. Supported: SELECT/WITH/VALUES, "
            "CREATE TABLE [AS], CREATE VIEW, INSERT, UPDATE, DELETE, MERGE, COPY ... TO a volume, "
            "TRUNCATE, DROP, DESCRIBE, SHOW, USE, GRANT/REVOKE, OPTIMIZE, VACUUM, RESTORE and "
            "catalog/schema/volume DDL."
        )
