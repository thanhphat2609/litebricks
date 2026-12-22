"""CREATE TABLE, CREATE VIEW and DROP."""

from __future__ import annotations

import duckdb
import pyarrow as pa
from sqlglot import exp

from ...catalog.models import Principal
from ...catalog.store import utcnow
from ...errors import AlreadyExists, BadRequest, NotFound, UnsupportedSql
from .results import Ctx, QueryResult


class Ddl:
    def _create(self, p: Principal, tree: exp.Create, ctx: Ctx, qid: str, etype: str, eid: str | None) -> QueryResult:
        kind = (tree.args.get("kind") or "").upper()
        replace, if_not_exists = bool(tree.args.get("replace")), bool(tree.args.get("exists"))
        if tree.args.get("properties") and any(
            isinstance(x, (exp.LocationProperty,)) for x in tree.args["properties"].expressions
        ):
            raise UnsupportedSql(
                "LOCATION is not supported in SQL; external tables are created via the API by an admin"
            )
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
            with self._stream(p, body, ctx) as (data, sources):
                info = self.tables.write(
                    p,
                    fn,
                    data,
                    mode="overwrite" if replace else "error",
                    overwrite_schema=True,
                    sources=sources,
                    entity_type=etype,
                    entity_id=eid or qid,
                )
            return QueryResult(
                statement_type="CREATE_TABLE_AS_SELECT",
                rows_affected=info["rows"],
                message=f"Table {fn} created with {info['rows']} rows",
            )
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
            selects.append(
                f"CAST(NULL AS {kind.sql(dialect='duckdb')}) AS {exp.to_identifier(name).sql(dialect='duckdb')}"
            )
            notnull[name] = any(
                isinstance(c.args.get("kind"), exp.NotNullColumnConstraint) for c in cd.args.get("constraints") or []
            )
        con = duckdb.connect()
        try:
            empty = con.sql("SELECT " + ", ".join(selects)).to_arrow_table().schema
        finally:
            con.close()
        return pa.schema([pa.field(f.name, f.type, nullable=not notnull.get(f.name, False)) for f in empty])

    def _create_view(
        self,
        p: Principal,
        fn: str,
        body: exp.Expression | None,
        ctx: Ctx,
        replace: bool,
        if_not_exists: bool,
        qid: str,
        etype: str,
        eid: str | None,
    ) -> QueryResult:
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
                (sql, utcnow(), *fn.split(".")),
            )
        else:
            self.catalog.register_table(p, fn, "VIEW", view_definition=sql)
        self.store.add_lineage(bound.sources, fn, etype, eid or qid)
        return QueryResult(statement_type="CREATE_VIEW", message=f"View {fn} created")

    def _exists(self, fn: str) -> bool:
        c, s, t = fn.split(".")
        return (
            self.store.query_one("SELECT 1 FROM tables WHERE catalog=? AND schema_name=? AND name=?", (c, s, t))
            is not None
        )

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
                raise BadRequest(
                    f"'{fn}' is a {'view' if info.table_type == 'VIEW' else 'table'}; "
                    f"use DROP {'VIEW' if info.table_type == 'VIEW' else 'TABLE'}"
                )
            self.tables.drop(p, fn)
        except NotFound:
            if tree.args.get("exists"):
                return QueryResult(statement_type=f"DROP_{kind}", message=f"{fn} does not exist")
            raise
        return QueryResult(statement_type=f"DROP_{kind}", message=f"{kind.title()} {fn} dropped")
