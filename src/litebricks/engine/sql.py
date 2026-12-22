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

import base64
import datetime as dt
import decimal
import math
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any

import duckdb
import pyarrow as pa
import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from ..catalog.models import Principal
from ..catalog.permissions import Evaluator
from ..catalog.store import utcnow
from ..config import norm_ident
from ..storage import is_remote
from ..errors import (AlreadyExists, BadRequest, LiteBricksError, NotFound, PermissionDenied,
                      UnsupportedSql)
from .merge import merge
from .volume_copy import copy_to_volume

if TYPE_CHECKING:
    from ..runtime import Runtime

MAX_VIEW_DEPTH = 8
DENIED_FUNCTIONS = {"duckdb_secrets", "which_secret", "duckdb_extensions"}
_VOL_RE = re.compile(r"^/Volumes/([^/]+)/([^/]+)/([^/]+)(?:/(.*))?$", re.IGNORECASE | re.DOTALL)


# ====================================================================== results
@dataclass
class QueryResult:
    columns: list[dict] = field(default_factory=list)
    rows: list[list] = field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    statement_type: str = "SELECT"
    message: str | None = None
    rows_affected: int | None = None
    duration_ms: int = 0
    query_id: str = ""
    session: dict | None = None  # updated {catalog, schema} after USE

    def to_dict(self) -> dict:
        return {
            "query_id": self.query_id, "statement_type": self.statement_type, "columns": self.columns,
            "rows": self.rows, "row_count": self.row_count, "truncated": self.truncated,
            "message": self.message, "rows_affected": self.rows_affected,
            "duration_ms": self.duration_ms, "session": self.session,
        }


@dataclass
class Frame:
    """A result of an earlier notebook cell (Polars or Arrow) that SQL can read by name."""
    data: Any
    sources: list[str] = field(default_factory=list)


@dataclass
class Ctx:
    catalog: str | None = None
    schema: str | None = None
    frames: dict[str, Frame] = field(default_factory=dict)      # lower-case name -> frame; they win over tables
    keep: bool = False                  # keep the full result of a query in ``result``, not only the rows shown
    result: pa.Table | None = None
    sources: list[str] = field(default_factory=list)            # tables read by the last query


@dataclass
class _Bound:
    tree: exp.Expression
    datasets: dict[str, Any]
    sources: list[str]
    volume_dirs: list[str]


def _json_safe(v: Any) -> Any:
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else str(v)
    if isinstance(v, (dt.datetime, dt.date, dt.time)):
        return v.isoformat()
    if isinstance(v, dt.timedelta):
        return str(v)
    if isinstance(v, decimal.Decimal):
        return str(v)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return "base64:" + base64.b64encode(bytes(v)).decode()
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, dict):
        return {str(k): _json_safe(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_json_safe(x) for x in v]
    return str(v)


# ====================================================================== text helpers
def split_statements(sql: str) -> list[str]:
    """Split on top-level ';', dropping comments, honouring '..', "..", `..` quoting."""
    out: list[str] = []
    buf: list[str] = []
    i, n, quote = 0, len(sql), None
    while i < n:
        ch = sql[i]
        if quote:
            buf.append(ch)
            if ch == quote:
                if i + 1 < n and sql[i + 1] == quote:
                    buf.append(sql[i + 1])
                    i += 1
                else:
                    quote = None
        elif ch in "'\"`":
            quote = ch
            buf.append(ch)
        elif sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j == -1 else j
            buf.append(" ")
            continue
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            i = n if j == -1 else j + 2
            buf.append(" ")
            continue
        elif ch == ";":
            out.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
        i += 1
    out.append("".join(buf))
    return [s.strip() for s in out if s.strip()]


_SECRET_RE = re.compile(r"(?i)\b(password|passwd|secret|token)(\s*=?\s*)'(?:[^']|'')*'")


def _is_connection_ddl(sql: str | None) -> bool:
    return bool(sql) and re.match(r"\s*(CREATE|ALTER)\s+(OR\s+REPLACE\s+)?CONNECTION\b", sql, re.IGNORECASE) is not None


def redact_secrets(text: str | None) -> str | None:
    """Mask quoted values of password/secret/token keys (used for query history of CREATE CONNECTION)."""
    return None if text is None else _SECRET_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}'***'", text)


def _unq(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "`\"'":
        s = s[1:-1]
    return s


def _name(s: str) -> str:
    """Normalise a dotted name from a command, allowing `quoted.parts`."""
    parts = re.findall(r"`[^`]*`|\"[^\"]*\"|[^.`\"]+", s.strip())
    return ".".join(_unq(p).strip() for p in parts if p != ".")


def _sqlstr(s: str | None) -> str | None:
    return None if s is None else s.replace("''", "'")


def _R(pattern: str) -> re.Pattern:
    return re.compile(pattern, re.IGNORECASE | re.DOTALL)


_NAME = r"((?:`[^`]+`|\"[^\"]+\"|[\w@+\-]+)(?:\.(?:`[^`]+`|\"[^\"]+\"|[\w@+\-]+))*)"
_IFNE = r"(IF\s+NOT\s+EXISTS\s+)?"
_COMMENT = r"(?:\s+COMMENT\s+'((?:[^']|'')*)')?"
_SECURABLE = r"(CATALOG|SCHEMA|TABLE|VOLUME|CONNECTION)"

CMD = {
    "use": _R(rf"^USE\s+(?:(CATALOG|SCHEMA|DATABASE)\s+)?{_NAME}$"),
    "create_connection": _R(rf"^CREATE\s+CONNECTION\s+{_IFNE}{_NAME}\s+TYPE\s+(\w+)(?:\s+COMMENT\s+'((?:[^']|'')*)')?\s+OPTIONS\s*\((.*)\)$"),
    "show_connections": _R(r"^SHOW\s+CONNECTIONS$"),
    "drop_connection": _R(rf"^DROP\s+CONNECTION\s+(IF\s+EXISTS\s+)?{_NAME}$"),
    "show_catalogs": _R(r"^SHOW\s+CATALOGS$"),
    "show_schemas": _R(rf"^SHOW\s+(?:SCHEMAS|DATABASES)(?:\s+(?:IN|FROM)\s+{_NAME})?$"),
    "show_tables": _R(rf"^SHOW\s+TABLES(?:\s+(?:IN|FROM)\s+{_NAME})?$"),
    "show_volumes": _R(rf"^SHOW\s+VOLUMES(?:\s+(?:IN|FROM)\s+{_NAME})?$"),
    "show_grants": _R(rf"^SHOW\s+GRANTS\s+ON\s+(?:{_SECURABLE}\s+{_NAME}|(METASTORE))$"),
    "create_catalog": _R(rf"^CREATE\s+CATALOG\s+{_IFNE}{_NAME}{_COMMENT}$"),
    "create_schema": _R(rf"^CREATE\s+(?:SCHEMA|DATABASE)\s+{_IFNE}{_NAME}{_COMMENT}$"),
    "create_volume": _R(rf"^CREATE\s+VOLUME\s+{_IFNE}{_NAME}{_COMMENT}$"),
    "drop_container": _R(rf"^DROP\s+(CATALOG|SCHEMA|DATABASE|VOLUME)\s+(IF\s+EXISTS\s+)?{_NAME}(\s+CASCADE)?$"),
    "grant": _R(rf"^GRANT\s+(.+?)\s+ON\s+(?:{_SECURABLE}\s+{_NAME}|(METASTORE))\s+TO\s+(.+)$"),
    "revoke": _R(rf"^REVOKE\s+(.+?)\s+ON\s+(?:{_SECURABLE}\s+{_NAME}|(METASTORE))\s+FROM\s+(.+)$"),
    "describe": _R(rf"^(?:DESCRIBE|DESC)\s+(?:(DETAIL|HISTORY|EXTENDED|TABLE)\s+)?{_NAME}$"),
    "optimize": _R(rf"^OPTIMIZE\s+{_NAME}$"),
    "vacuum": _R(rf"^VACUUM\s+{_NAME}(?:\s+RETAIN\s+(\d+)\s+HOURS?)?(\s+DRY\s+RUN)?$"),
    "restore": _R(rf"^RESTORE\s+(?:TABLE\s+)?{_NAME}\s+TO\s+(?:(VERSION)|(TIMESTAMP))\s+AS\s+OF\s+(\d+|'[^']*')$"),
    "truncate": _R(rf"^TRUNCATE\s+TABLE\s+{_NAME}$"),
    "comment_on": _R(rf"^COMMENT\s+ON\s+{_SECURABLE}\s+{_NAME}\s+IS\s+'((?:[^']|'')*)'$"),
    "alter_owner": _R(rf"^ALTER\s+{_SECURABLE}\s+{_NAME}\s+OWNER\s+TO\s+(.+)$"),
}


# ====================================================================== service
class SqlService:
    def __init__(self, rt: "Runtime"):
        self.rt = rt
        self.catalog = rt.catalog
        self.store = rt.store
        self.tables = rt.tables
        self.settings = rt.settings

    # ------------------------------------------------------------------ public API
    def execute(self, p: Principal, sql: str, catalog: str | None = None, schema: str | None = None,
                limit: int | None = None, entity_type: str = "SQL", entity_id: str | None = None,
                record: bool = True, ctx: Ctx | None = None) -> QueryResult:
        """Run one or more statements; returns the result of the last one. ``ctx`` keeps USE and frames between calls."""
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
            for st in statements:
                ctx.result, ctx.sources = None, []
                result = self._run_statement(p, st, ctx, limit, qid, entity_type, entity_id)
            result.session = {"catalog": ctx.catalog, "schema": ctx.schema}
            return result
        except Exception as e:
            status, error = "FAILED", str(e)
            wrapped = self._wrap(e)
            if wrapped is e:
                raise
            raise wrapped from (None if isinstance(e, LiteBricksError) else e)
        finally:
            ms = int((time.perf_counter() - started) * 1000)
            if result is not None:
                result.duration_ms, result.query_id = ms, qid
            if record:
                try:
                    stmt_text, err_text = (redact_secrets(sql), redact_secrets(error)) if _is_connection_ddl(sql) else (sql, error)
                    self.store.execute(
                        "INSERT INTO query_history(id, principal, statement, status, error, row_count,"
                        " duration_ms, started_at) VALUES (?,?,?,?,?,?,?,?)",
                        (qid, p.name, stmt_text[:20000], status, err_text,
                         result.row_count if result else None, ms, started_at))
                except Exception:  # history must never break a query
                    pass

    def query_arrow(self, p: Principal, sql: str, catalog: str | None = None,
                    schema: str | None = None, sources_out: list | None = None) -> pa.Table:
        """Run a single read-only query and return the full result as Arrow (used by the SDK)."""
        ctx = Ctx(catalog and norm_ident(catalog, "catalog"), schema and norm_ident(schema, "schema"))
        statements = split_statements(sql)
        if len(statements) != 1:
            raise BadRequest("query_arrow expects exactly one statement")
        tree = self._parse(statements[0])
        if not isinstance(tree, (exp.Query, exp.Values)):
            raise BadRequest("lb.sql() returns data, so it needs a SELECT/WITH/VALUES query; "
                             "use lb.execute() for DDL/DML")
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

    # ------------------------------------------------------------------ dispatch
    @staticmethod
    def _wrap(e: Exception) -> Exception:
        if isinstance(e, LiteBricksError):
            return e
        if isinstance(e, duckdb.InterruptException):
            return BadRequest("Query cancelled: exceeded the time limit")
        if isinstance(e, duckdb.PermissionException):
            return PermissionDenied(f"Access denied by the SQL sandbox: {e}")
        if isinstance(e, duckdb.Error):
            return BadRequest(f"SQL error: {e}")
        if isinstance(e, (SqlglotError, pa.ArrowInvalid, pa.ArrowNotImplementedError)):
            return BadRequest(f"SQL error: {e}")
        return e

    def _parse(self, stmt: str) -> exp.Expression:
        try:
            tree = sqlglot.parse_one(stmt, read="duckdb")
        except SqlglotError as e:
            raise BadRequest(f"SQL syntax error: {e}") from None
        if tree is None:
            raise BadRequest("Empty SQL statement")
        return tree

    def _run_statement(self, p: Principal, stmt: str, ctx: Ctx, limit: int | None, qid: str,
                       entity_type: str, entity_id: str | None) -> QueryResult:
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
            "CREATE TABLE [AS], CREATE VIEW, INSERT, UPDATE, DELETE, MERGE, COPY ... TO a volume, TRUNCATE, DROP, DESCRIBE, SHOW, USE, "
            "GRANT/REVOKE, OPTIMIZE, VACUUM, RESTORE and catalog/schema/volume DDL.")

    # ------------------------------------------------------------------ name helpers
    def _qualify(self, name: str | list[str], ctx: Ctx, levels: int, what: str) -> str:
        raw = name if isinstance(name, list) else _name(name).split(".")
        parts = [norm_ident(x, what) for x in raw]
        if len(parts) > levels:
            raise BadRequest(f"Too many name parts in '{name}' for a {what}")
        need = levels - len(parts)
        if need:  # missing leading parts come from the session: [catalog, schema][:need]
            fill = [ctx.catalog, ctx.schema][:need]
            if any(d is None for d in fill):
                raise BadRequest(
                    f"'{name}' is not fully qualified and no current catalog/schema is set; "
                    "use catalog.schema.name or run USE CATALOG / USE SCHEMA first")
            parts = fill + parts
        return ".".join(parts)

    def _table_name(self, t: exp.Table, ctx: Ctx) -> str:
        if not isinstance(t.this, exp.Identifier):
            raise BadRequest("Expected a table name")
        segs = [x for x in (t.catalog, t.db, t.name) if x]
        return self._qualify(segs, ctx, 3, "table")

    # ------------------------------------------------------------------ binding (permissions + rewrite)
    def _bind_top(self, p: Principal, tree: exp.Expression, ctx: Ctx) -> _Bound:
        tree = tree.copy()
        st = _BindState()
        self._bind(tree, self.catalog.authz(p), p, ctx, st, 0, ())
        return _Bound(tree, st.datasets, st.sources, st.volume_dirs)

    def _bind(self, tree: exp.Expression, ev: Evaluator, p: Principal, ctx: Ctx, st: "_BindState",
              depth: int, stack: tuple[str, ...]) -> None:
        if depth > MAX_VIEW_DEPTH:
            raise BadRequest(f"View nesting deeper than {MAX_VIEW_DEPTH}")
        # /Volumes/... string literals -> real paths (after READ VOLUME check)
        for lit in list(tree.find_all(exp.Literal)):
            if not (lit.is_string and lit.this.lower().startswith("/volumes/")):
                continue
            host = lit.find_ancestor(exp.Table)  # only file references in FROM, never ordinary strings
            if host is not None and not isinstance(host.this, exp.Identifier):
                real, root = self._volume_path(ev, lit.this, st)
                lit.replace(exp.Literal.string(real))
        for fn in tree.find_all(exp.Anonymous):
            if fn.name.lower() in DENIED_FUNCTIONS:
                raise PermissionDenied(f"Function '{fn.name}' is not allowed")
        ctes = {c.alias.lower() for c in tree.find_all(exp.CTE) if c.alias}
        for t in list(tree.find_all(exp.Table)):
            if not isinstance(t.this, exp.Identifier):
                continue  # table function such as range()/read_csv(); sandboxed at the DuckDB level
            if t.this.quoted and not t.db and not t.catalog and ("/" in t.name or "\\" in t.name):
                # FROM 'path/to/file' : a file reference, not a catalog table
                if t.name.lower().startswith("/volumes/"):
                    real, root = self._volume_path(ev, t.name, st)
                    t.set("this", exp.to_identifier(real, quoted=True))
                continue
            if not t.db and not t.catalog and t.name.lower() in ctes:
                continue
            frame = ctx.frames.get(t.name.lower()) if not t.db and not t.catalog else None
            if frame is not None:
                internal = st.aliases.setdefault((t.name.lower(), "frame"), f"__lb_{len(st.aliases)}")
                st.datasets[internal] = frame.data
                st.sources.extend(frame.sources)
                alias = t.args.get("alias")
                t.replace(exp.Table(this=exp.to_identifier(internal), alias=alias.copy() if alias is not None
                                    else exp.TableAlias(this=exp.to_identifier(t.name))))
                continue
            full = self._table_name(t, ctx)
            c, s, _ = full.split(".")
            ev.require_usage(c, s)
            info = self.catalog.find_table(full)
            ev.require("SELECT", "TABLE", info.full_name)
            st.sources.append(info.full_name)
            version = t.args.get("version")
            t.set("version", None)
            alias = t.args.get("alias")
            alias = alias.copy() if alias is not None else exp.TableAlias(this=exp.to_identifier(info.name))
            if info.table_type == "VIEW":
                if version is not None:
                    raise UnsupportedSql("Time travel is not supported on views")
                if info.full_name in stack:
                    raise BadRequest(f"Cyclic view definition involving '{info.full_name}'")
                body = self._parse(info.view_definition or "")
                owner = self.catalog.get_principal(info.owner)
                self._bind(body, self.catalog.authz(owner), owner, Ctx(), st, depth + 1,
                           stack + (info.full_name,))
                t.replace(exp.Subquery(this=body, alias=alias))
                continue
            ver = None
            if version is not None:
                lit = version.expression
                if version.name.upper() == "VERSION":
                    ver = int(lit.this)
                else:
                    ver = str(lit.this)
            key = (info.full_name, ver)
            internal = st.aliases.get(key)
            if internal is None:
                internal = f"__lb_{len(st.aliases)}"
                st.aliases[key] = internal
                st.datasets[internal] = self.tables.arrow_dataset(info, ver)
            t.replace(exp.Table(this=exp.to_identifier(internal), alias=alias))

    def _volume_path(self, ev: Evaluator, path: str, st: "_BindState") -> tuple[str, str]:
        """(real path, volume root) for a /Volumes path, checking READ VOLUME."""
        m = _VOL_RE.match(path.replace("\\", "/"))
        if not m:
            raise BadRequest(f"Invalid volume path '{path}'")
        c, s, v = (norm_ident(x, "volume path part") for x in m.group(1, 2, 3))
        rel = m.group(4) or ""
        ev.require_usage(c, s)
        info = self.catalog._volume(c, s, v)
        ev.require("READ VOLUME", "VOLUME", info.full_name)
        if ".." in PurePosixPath(rel).parts:
            raise PermissionDenied("Path escapes the volume root")
        location = info.storage_location
        if is_remote(location):   # blob volume: query the local mirror
            location = self.settings.storage.volume_local(location).as_posix()
        root = location.replace("\\", "/").rstrip("/")
        st.volume_dirs.append(root)
        st.sources.append(f"volume:{info.full_name}")
        return (f"{root}/{rel}" if rel else root), root

    # ------------------------------------------------------------------ DuckDB plumbing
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

    # ------------------------------------------------------------------ SELECT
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
        rows = [[_json_safe(v) for v in r] for r in rows[:limit]]
        return QueryResult(columns=cols, rows=rows, row_count=len(rows), truncated=truncated,
                           statement_type="SELECT")

    def _select_arrow(self, p: Principal, tree: exp.Expression, ctx: Ctx) -> tuple[pa.Table, list[str]]:
        bound = self._bind_top(p, tree, ctx)
        return self._arrow(bound), bound.sources

    # ------------------------------------------------------------------ CREATE
    def _create(self, p: Principal, tree: exp.Create, ctx: Ctx, qid: str, etype: str,
                eid: str | None) -> QueryResult:
        kind = (tree.args.get("kind") or "").upper()
        replace, if_not_exists = bool(tree.args.get("replace")), bool(tree.args.get("exists"))
        if tree.args.get("properties") and any(
                isinstance(x, (exp.LocationProperty,)) for x in tree.args["properties"].expressions):
            raise UnsupportedSql("LOCATION is not supported in SQL; external tables are created via the API by an admin")
        target = tree.this
        cols_def = None
        if isinstance(target, exp.Schema):
            cols_def, target = target.expressions, target.this
        if not isinstance(target, exp.Table):
            raise UnsupportedSql(f"Unsupported CREATE {kind}")
        fn = self._table_name(target, ctx)
        body = tree.expression

        if kind == "VIEW":
            return self._create_view(p, fn, body, ctx, replace, if_not_exists, qid, etype, eid)
        if kind != "TABLE":
            raise UnsupportedSql(f"CREATE {kind} is not supported")
        if tree.args.get("temporary"):
            raise UnsupportedSql("TEMPORARY tables are not supported")
        exists = self._exists(fn)
        if exists and if_not_exists:
            return QueryResult(statement_type="CREATE_TABLE", message=f"Table {fn} already exists")
        if isinstance(body, (exp.Query, exp.Values)):  # CTAS
            data, sources = self._select_arrow(p, body, ctx)
            info = self.tables.write(p, fn, data, mode="overwrite" if replace else "error",
                                     overwrite_schema=True, sources=sources, entity_type=etype,
                                     entity_id=eid or qid)
            return QueryResult(statement_type="CREATE_TABLE_AS_SELECT", rows_affected=info["rows"],
                               message=f"Table {fn} created with {info['rows']} rows")
        if cols_def is None:
            raise BadRequest("CREATE TABLE needs a column list or AS SELECT")
        schema = self._schema_from_coldefs(cols_def)
        if exists and replace:
            self.tables.drop(p, fn)
        self.tables.create_table(p, fn, schema)
        return QueryResult(statement_type="CREATE_TABLE", message=f"Table {fn} created")

    def _schema_from_coldefs(self, cols: list[exp.Expression]) -> pa.Schema:
        selects, notnull = [], {}
        for cd in cols:
            if not isinstance(cd, exp.ColumnDef):
                raise UnsupportedSql("Only plain column definitions are supported in CREATE TABLE")
            name = cd.name
            kind = cd.args.get("kind")
            if kind is None:
                raise BadRequest(f"Column '{name}' needs a data type")
            selects.append(f"CAST(NULL AS {kind.sql(dialect='duckdb')}) AS {exp.to_identifier(name).sql(dialect='duckdb')}")
            notnull[name] = any(isinstance(c.args.get("kind"), exp.NotNullColumnConstraint)
                                for c in cd.args.get("constraints") or [])
        con = duckdb.connect()
        try:
            empty = con.sql("SELECT " + ", ".join(selects)).to_arrow_table().schema
        finally:
            con.close()
        return pa.schema([pa.field(f.name, f.type, nullable=not notnull.get(f.name, False)) for f in empty])

    def _create_view(self, p: Principal, fn: str, body: exp.Expression | None, ctx: Ctx, replace: bool,
                     if_not_exists: bool, qid: str, etype: str, eid: str | None) -> QueryResult:
        if not isinstance(body, (exp.Query, exp.Values)):
            raise BadRequest("CREATE VIEW needs AS SELECT ...")
        qualified = body.copy()
        for t in qualified.find_all(exp.Table):  # store fully-qualified names -> context independent
            if isinstance(t.this, exp.Identifier):
                ctes = {c.alias.lower() for c in qualified.find_all(exp.CTE) if c.alias}
                if not t.db and not t.catalog and t.name.lower() in ctes:
                    continue
                c, s, n = self._table_name(t, ctx).split(".")
                t.set("catalog", exp.to_identifier(c))
                t.set("db", exp.to_identifier(s))
                t.set("this", exp.to_identifier(n))
        bound = self._bind_top(p, qualified, Ctx())  # permission check for the creator
        sql = qualified.sql(dialect="duckdb")
        if self._exists(fn):
            if if_not_exists:
                return QueryResult(statement_type="CREATE_VIEW", message=f"View {fn} already exists")
            if not replace:
                raise AlreadyExists(f"Table or view '{fn}' already exists")
            info = self.catalog.find_table(fn)
            if info.table_type != "VIEW":
                raise BadRequest(f"'{fn}' is a table, not a view")
            self.catalog.authz(p).require_manage("TABLE", fn)
            self.store.execute(
                "UPDATE tables SET view_definition=?, updated_at=? WHERE catalog=? AND schema_name=? AND name=?",
                (sql, utcnow(), *fn.split(".")))
        else:
            self.catalog.register_table(p, fn, "VIEW", view_definition=sql)
        self.store.add_lineage(bound.sources, fn, etype, eid or qid)
        return QueryResult(statement_type="CREATE_VIEW", message=f"View {fn} created")

    def _exists(self, fn: str) -> bool:
        c, s, t = fn.split(".")
        return self.store.query_one(
            "SELECT 1 FROM tables WHERE catalog=? AND schema_name=? AND name=?", (c, s, t)) is not None

    # ------------------------------------------------------------------ INSERT
    def _insert(self, p: Principal, tree: exp.Insert, ctx: Ctx, qid: str, etype: str,
                eid: str | None) -> QueryResult:
        target, col_names = tree.this, None
        if isinstance(target, exp.Schema):
            col_names, target = [c.name for c in target.expressions], target.this
        if not isinstance(target, exp.Table):
            raise UnsupportedSql("Unsupported INSERT target")
        if tree.args.get("conflict") or tree.args.get("returning"):
            raise UnsupportedSql("INSERT ... ON CONFLICT / RETURNING is not supported")
        body = tree.expression
        if not isinstance(body, (exp.Query, exp.Values)):
            raise BadRequest("INSERT needs VALUES or a SELECT")
        fn = self._table_name(target, ctx)
        info = self.tables._modify_access(p, fn)
        if info.table_type == "VIEW":
            raise BadRequest("Cannot insert into a view")
        data, sources = self._select_arrow(p, body, ctx)
        tschema = pa.schema(self.tables.open_delta(info).schema().to_arrow())
        names = col_names if col_names is not None else tschema.names
        lower_target = {n.lower(): n for n in tschema.names}
        names = [lower_target.get(n.lower(), n) for n in names]
        unknown = [n for n in names if n not in tschema.names]
        if unknown:
            raise BadRequest(f"Unknown column(s) {unknown} for table '{fn}'")
        if data.num_columns != len(names):
            raise BadRequest(f"INSERT supplies {data.num_columns} column(s) but {len(names)} expected")
        if len(set(names)) != len(names):
            raise BadRequest("Duplicate column in INSERT column list")
        provided = {n: data.column(i) for i, n in enumerate(names)}
        arrays = []
        for f in tschema:
            col = provided.get(f.name)
            arrays.append(pa.nulls(data.num_rows, f.type) if col is None else col.cast(f.type))
        aligned = pa.Table.from_arrays(arrays, schema=tschema)
        mode = "overwrite" if tree.args.get("overwrite") else "append"
        res = self.tables.write(p, fn, aligned, mode=mode, sources=sources, entity_type=etype,
                                entity_id=eid or qid)
        return QueryResult(statement_type="INSERT", rows_affected=res["rows"],
                           message=f"{res['rows']} row(s) inserted into {fn}")

    # ------------------------------------------------------------------ DELETE / UPDATE / DROP
    @staticmethod
    def _predicate(where: exp.Where | None) -> str | None:
        if where is None:
            return None
        e = where.this.copy()
        if any(True for _ in e.find_all(exp.Subquery, exp.Select)):
            raise UnsupportedSql("Subqueries in DELETE/UPDATE predicates are not supported")
        for col in e.find_all(exp.Column):
            col.set("table", None)
        return e.sql(dialect="postgres")

    def _delete(self, p: Principal, tree: exp.Delete, ctx: Ctx) -> QueryResult:
        if tree.args.get("using") or tree.args.get("returning"):
            raise UnsupportedSql("DELETE ... USING / RETURNING is not supported")
        fn = self._table_name(tree.this, ctx)
        r = self.tables.delete_where(p, fn, self._predicate(tree.args.get("where")))
        return QueryResult(statement_type="DELETE", rows_affected=r["rows"],
                           message=f"{r['rows']} row(s) deleted from {fn}")

    def _update(self, p: Principal, tree: exp.Update, ctx: Ctx) -> QueryResult:
        if tree.args.get("from") or tree.args.get("returning"):
            raise UnsupportedSql("UPDATE ... FROM / RETURNING is not supported")
        fn = self._table_name(tree.this, ctx)
        updates: dict[str, str] = {}
        for eq in tree.expressions:
            if not isinstance(eq, exp.EQ) or not isinstance(eq.this, exp.Column):
                raise BadRequest("UPDATE SET expects column = expression")
            val = eq.expression.copy()
            if any(True for _ in val.find_all(exp.Subquery, exp.Select)):
                raise UnsupportedSql("Subqueries in UPDATE SET are not supported")
            for col in val.find_all(exp.Column):
                col.set("table", None)
            updates[eq.this.name] = val.sql(dialect="postgres")
        r = self.tables.update_where(p, fn, updates, self._predicate(tree.args.get("where")))
        return QueryResult(statement_type="UPDATE", rows_affected=r["rows"],
                           message=f"{r['rows']} row(s) updated in {fn}")

    def _drop(self, p: Principal, tree: exp.Drop, ctx: Ctx) -> QueryResult:
        kind = (tree.args.get("kind") or "").upper()
        if kind not in ("TABLE", "VIEW"):
            raise UnsupportedSql(f"DROP {kind} is not supported here")
        targets = tree.args.get("tables") or ([tree.this] if tree.this is not None else [])
        if len(targets) != 1 or not isinstance(targets[0], exp.Table):
            raise BadRequest("DROP takes exactly one table or view name")
        fn = self._table_name(targets[0], ctx)
        try:
            c, s, _ = fn.split(".")
            self.catalog.authz(p).require_usage(c, s)
            info = self.catalog.find_table(fn)
            if (info.table_type == "VIEW") != (kind == "VIEW"):
                raise BadRequest(f"'{fn}' is a {'view' if info.table_type == 'VIEW' else 'table'}; use DROP {'VIEW' if info.table_type == 'VIEW' else 'TABLE'}")
            self.tables.drop(p, fn)
        except NotFound:
            if tree.args.get("exists"):
                return QueryResult(statement_type=f"DROP_{kind}", message=f"{fn} does not exist")
            raise
        return QueryResult(statement_type=f"DROP_{kind}", message=f"{kind.title()} {fn} dropped")

    # ------------------------------------------------------------------ Unity-Catalog style commands
    def _try_command(self, p: Principal, stmt: str, ctx: Ctx) -> QueryResult | None:
        flat = re.sub(r"\s+", " ", stmt)
        for key, rx in CMD.items():
            # whitespace is flattened for matching, except CREATE CONNECTION whose quoted password must stay byte-exact
            m = rx.match(stmt if key == "create_connection" else flat)
            if m:
                return getattr(self, f"_cmd_{key}")(p, ctx, *m.groups())
        return None

    @staticmethod
    def _table_result(cols: list[tuple[str, str]], rows: list[list], stype: str,
                      message: str | None = None) -> QueryResult:
        return QueryResult(columns=[{"name": n, "type": t} for n, t in cols],
                           rows=[[_json_safe(v) for v in r] for r in rows], row_count=len(rows),
                           statement_type=stype, message=message)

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
        return QueryResult(statement_type="USE", message=f"Using {ctx.catalog}" + (f".{ctx.schema}" if ctx.schema else ""))

    # -- connections ------------------------------------------------------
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
        self.rt.connections.create(p, _name(name), ctype.lower(), o, password, _sqlstr(comment), if_not_exists=bool(ine))
        return QueryResult(statement_type="CREATE_CONNECTION", message=f"Connection {_name(name).lower()} created")

    def _cmd_show_connections(self, p, ctx):
        rows = [[c["name"], c["connection_type"], c["options"].get("host") or c["options"].get("path"),
                 c["options"].get("database"), c["owner"], c["comment"]] for c in self.rt.connections.list(p)]
        return self._table_result([("name", "VARCHAR"), ("connection_type", "VARCHAR"), ("host", "VARCHAR"),
                                   ("database", "VARCHAR"), ("owner", "VARCHAR"), ("comment", "VARCHAR")], rows, "SHOW")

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
        return self._table_result([("catalog", "VARCHAR"), ("schema", "VARCHAR"), ("table_name", "VARCHAR"),
                                   ("table_type", "VARCHAR")], rows, "SHOW")

    def _cmd_show_volumes(self, p, ctx, scope):
        c, s = self._scope2(scope, ctx)
        rows = [[v.catalog, v.schema_name, v.name, v.volume_type] for v in self.catalog.list_volumes(p, c, s)]
        return self._table_result([("catalog", "VARCHAR"), ("schema", "VARCHAR"), ("volume_name", "VARCHAR"),
                                   ("volume_type", "VARCHAR")], rows, "SHOW")

    def _cmd_show_grants(self, p, ctx, stype, name, meta):
        if meta:
            stype, name = "METASTORE", "metastore"
        else:
            levels = {"CATALOG": 1, "SCHEMA": 2, "TABLE": 3, "VOLUME": 3, "CONNECTION": 1}[stype.upper()]
            name = self._qualify(name, ctx, levels, stype.lower())
        rows = [[g.principal, g.privilege, g.securable_type, g.securable_name, g.granted_by]
                for g in self.catalog.list_grants(p, stype, name)]
        return self._table_result([("principal", "VARCHAR"), ("privilege", "VARCHAR"),
                                   ("object_type", "VARCHAR"), ("object_key", "VARCHAR"),
                                   ("granted_by", "VARCHAR")], rows, "SHOW")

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
                "SELECT 1 FROM volumes WHERE catalog=? AND schema_name=? AND name=?", tuple(full.split("."))):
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

    def _cmd_describe(self, p, ctx, mode, name):
        fn = self._qualify(name, ctx, 3, "table")
        mode = (mode or "").upper()
        if mode == "HISTORY":
            rows = [[h["version"], h["timestamp"], h["operation"], h["parameters"], h["metrics"]]
                    for h in self.tables.history(p, fn)]
            return self._table_result([("version", "BIGINT"), ("timestamp", "VARCHAR"), ("operation", "VARCHAR"),
                                       ("operationParameters", "JSON"), ("operationMetrics", "JSON")], rows, "DESCRIBE")
        d = self.tables.describe(p, fn)
        if mode == "DETAIL":
            keys = ["full_name", "table_type", "data_format", "storage_location", "owner", "comment",
                    "created_at", "updated_at", "version", "num_files", "size_bytes", "partition_columns"]
            return self._table_result([(k, "VARCHAR") for k in keys], [[d.get(k) for k in keys]], "DESCRIBE")
        if d["table_type"] == "VIEW":
            res = self._select(p, self._parse(f"SELECT * FROM {fn} LIMIT 0"), ctx, 0)
            cols = [{"name": c["name"], "type": c["type"], "nullable": True} for c in res.columns]
        else:
            cols = d["columns"]
        rows = [[c["name"], c["type"], c["nullable"]] for c in cols]
        if mode == "EXTENDED":
            rows += [["", "", None], ["# Detailed Table Information", "", None]]
            rows += [[k, str(d.get(k)), None] for k in ("full_name", "table_type", "owner", "storage_location",
                                                        "created_at", "version", "comment")]
        return self._table_result([("col_name", "VARCHAR"), ("data_type", "VARCHAR"), ("nullable", "BOOLEAN")],
                                  rows, "DESCRIBE")

    def _cmd_optimize(self, p, ctx, name):
        fn = self._qualify(name, ctx, 3, "table")
        m = self.tables.optimize(p, fn)
        return QueryResult(statement_type="OPTIMIZE", message=f"Optimized {fn}: {m}")

    def _cmd_vacuum(self, p, ctx, name, hours, dry):
        fn = self._qualify(name, ctx, 3, "table")
        r = self.tables.vacuum(p, fn, retention_hours=int(hours) if hours else 168, dry_run=bool(dry))
        return QueryResult(statement_type="VACUUM", message=f"{'Would delete' if dry else 'Deleted'} {r['files']} file(s) from {fn}")

    def _cmd_restore(self, p, ctx, name, by_version, by_ts, value):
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
        {"CATALOG": lambda: self.catalog.update_catalog(p, fn, comment=text),
         "SCHEMA": lambda: self.catalog.update_schema(p, fn, comment=text),
         "TABLE": lambda: self.catalog.update_table(p, fn, comment=text),
         "CONNECTION": lambda: self.rt.connections.update(p, fn, comment=text),
         "VOLUME": lambda: (_ for _ in ()).throw(UnsupportedSql("COMMENT ON VOLUME is not supported"))}[st]()
        return QueryResult(statement_type="COMMENT", message=f"Comment set on {st.lower()} {fn}")

    def _cmd_alter_owner(self, p, ctx, stype, name, owner):
        st, fn = self._securable_name(stype, name, None, ctx)
        self.catalog.set_owner(p, st, fn, _unq(owner))
        return QueryResult(statement_type="ALTER", message=f"Owner of {st.lower()} {fn} set to {_unq(owner)}")


@dataclass
class _BindState:
    datasets: dict[str, Any] = field(default_factory=dict)
    aliases: dict[tuple, str] = field(default_factory=dict)
    sources: list[str] = field(default_factory=list)
    volume_dirs: list[str] = field(default_factory=list)
