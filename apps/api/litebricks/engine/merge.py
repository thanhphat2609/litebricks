"""``MERGE INTO target USING source ON ... WHEN ...``: DuckDB computes the source, delta-rs applies it in one Delta
commit.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pyarrow as pa
from sqlglot import exp

from ..catalog.models import Principal
from ..errors import BadRequest, UnsupportedSql

if TYPE_CHECKING:
    from .sql import Ctx, SqlService


def _text(e: exp.Expression) -> str:
    """An expression in the dialect of delta-rs; ``catalog.schema.table.column`` is shortened to ``table.column``."""
    e = e.copy()
    if any(True for _ in e.find_all(exp.Subquery, exp.Select)):
        raise UnsupportedSql("MERGE conditions and values cannot contain subqueries; put them in the USING query")
    for col in e.find_all(exp.Column):
        col.set("db", None)
        col.set("catalog", None)
    return e.sql(dialect="postgres", identify=True)


def _column(name: str, columns: dict[str, str], table: str) -> str:
    try:
        return columns[name.lower()]
    except KeyError:
        raise BadRequest(f"MERGE: table '{table}' has no column '{name}'") from None


def merge(svc: SqlService, p: Principal, tree: exp.Merge, ctx: Ctx, etype: str, eid: str | None):
    from .arrow import _normalize_arrow
    from .sql import QueryResult

    target, using = tree.this, tree.args["using"]
    if tree.args.get("returning"):
        raise UnsupportedSql("MERGE ... RETURNING is not supported")
    fn = svc._table_name(target, ctx)
    info = svc.tables._modify_access(p, fn)
    svc.catalog.authz(p).require("SELECT", "TABLE", fn)
    t_alias, s_alias = target.alias or target.name, using.alias or getattr(using, "name", "")
    if not s_alias:
        raise BadRequest("MERGE: give the USING query a name, e.g. USING (SELECT ...) AS s")
    if t_alias.lower() == s_alias.lower():
        raise BadRequest("MERGE: the target and the source need different names; add an alias to one of them")
    source, sources = svc._select_arrow(p, exp.select("*").from_(using.copy()), ctx)
    delta = svc.tables.open_delta(info)
    names = pa.schema(delta.schema().to_arrow()).names
    columns = {n.lower(): n for n in names}
    m = delta.merge(
        _normalize_arrow(source), predicate=_text(tree.args["on"]), source_alias=s_alias, target_alias=t_alias
    )

    for w in tree.args["whens"].expressions:
        cond = _text(w.args["condition"]) if w.args.get("condition") is not None else None
        then, by_source = w.args["then"], bool(w.args.get("source"))
        if isinstance(then, exp.Var) and then.name.upper() == "DELETE":
            m = m.when_not_matched_by_source_delete(cond) if by_source else m.when_matched_delete(cond)
        elif isinstance(then, exp.Update):
            if any(isinstance(x, exp.Star) for x in then.expressions):
                if by_source:
                    raise BadRequest("MERGE: UPDATE SET * needs a matching source row")
                m = m.when_matched_update_all(predicate=cond)
                continue
            updates = {_column(x.this.name, columns, fn): _text(x.expression) for x in then.expressions}
            m = (
                m.when_not_matched_by_source_update(updates, cond)
                if by_source
                else m.when_matched_update(updates, cond)
            )
        elif isinstance(then, exp.Insert):
            if isinstance(then.this, exp.Star):
                m = m.when_not_matched_insert_all(predicate=cond)
                continue
            values = then.expression.expressions if then.expression is not None else []
            cols = [_column(c.name, columns, fn) for c in then.this.expressions] if then.this is not None else names
            if len(cols) != len(values):
                raise BadRequest(f"MERGE: INSERT has {len(cols)} column(s) but {len(values)} value(s)")
            m = m.when_not_matched_insert(dict(zip(cols, map(_text, values), strict=True)), cond)
        else:
            raise UnsupportedSql(f"MERGE: unsupported action '{then.sql()}'")
    try:
        r = m.execute()
    except Exception as e:  # noqa: BLE001
        text = str(e)
        if "multiple source rows" in text:
            text = "several source rows match the same target row; make the source unique first (GROUP BY or QUALIFY)"
        raise BadRequest(f"MERGE into '{fn}' failed: {text}") from None
    ins, upd, dele = (int(r.get(f"num_target_rows_{k}", 0)) for k in ("inserted", "updated", "deleted"))
    svc.catalog.touch_table(fn)
    svc.tables.after_write(p, fn, delta)
    svc.store.add_lineage(sources, fn, etype, eid)
    svc.store.audit(p.name, "MERGE_TABLE", fn, detail={"inserted": ins, "updated": upd, "deleted": dele})
    return QueryResult(
        statement_type="MERGE",
        rows_affected=ins + upd + dele,
        message=f"Merged into {fn}: {ins} inserted, {upd} updated, {dele} deleted",
    )
