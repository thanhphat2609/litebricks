"""INSERT, DELETE and UPDATE. MERGE is in ``engine/merge.py``."""

from __future__ import annotations

import pyarrow as pa
from sqlglot import exp

from ...catalog.models import Principal
from ...errors import BadRequest, UnsupportedSql
from .results import Ctx, QueryResult


class Dml:
    def _insert(self, p: Principal, tree: exp.Insert, ctx: Ctx, qid: str, etype: str, eid: str | None) -> QueryResult:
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
        res = self.tables.write(p, fn, aligned, mode=mode, sources=sources, entity_type=etype, entity_id=eid or qid)
        return QueryResult(
            statement_type="INSERT", rows_affected=res["rows"], message=f"{res['rows']} row(s) inserted into {fn}"
        )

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
        return QueryResult(
            statement_type="DELETE", rows_affected=r["rows"], message=f"{r['rows']} row(s) deleted from {fn}"
        )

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
        return QueryResult(
            statement_type="UPDATE", rows_affected=r["rows"], message=f"{r['rows']} row(s) updated in {fn}"
        )
