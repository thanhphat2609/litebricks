"""``COPY (query) TO '/Volumes/<catalog>/<schema>/<volume>/...' (FORMAT parquet, ...)``: files written by DuckDB into a
volume.

All DuckDB options work (``PARTITION_BY``, ``OVERWRITE``, CSV, JSON). On blob storage DuckDB writes to a scratch folder,
which is then uploaded, so the volume is never copied down first.
"""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from sqlglot import exp

from ..catalog.models import Principal
from ..errors import BadRequest, UnsupportedSql
from ..storage import is_remote

if TYPE_CHECKING:
    from .sql import Ctx, SqlService


def _is_on(params: dict[str, exp.Expression | None], name: str) -> bool:
    if name not in params:
        return False
    value = params[name]
    return value is None or value.sql().strip("'").upper() not in ("FALSE", "0")


def copy_to_volume(svc: SqlService, p: Principal, tree: exp.Copy, ctx: Ctx, etype: str, eid: str | None):
    from .sql import QueryResult

    files = tree.args.get("files") or []
    if tree.args.get("kind"):
        raise UnsupportedSql("COPY ... FROM is not supported. Use CREATE TABLE ... AS SELECT * FROM '/Volumes/...'")
    if len(files) != 1 or not files[0].name.lower().startswith("/volumes/"):
        raise BadRequest(
            "COPY writes into a volume: COPY (SELECT ...) TO '/Volumes/<catalog>/<schema>/<volume>/file.parquet'"
        )
    path = files[0].name
    info, rel = svc.catalog.volume_target(p, path, write=True)
    if not rel.strip("/"):
        raise BadRequest("COPY needs a file or folder name inside the volume")
    rel = "/".join(x for x in rel.split("/") if x not in ("", "."))
    params = {x.name.upper(): x.args.get("expression") for x in tree.args.get("params") or []}
    body = tree.this
    query = exp.select("*").from_(body.copy()) if isinstance(body, exp.Table) else body.unnest().copy()
    bound = svc._bind_top(p, query, ctx)
    options = ", ".join(x.sql(dialect="duckdb") for x in tree.args.get("params") or [])

    remote = is_remote(info.storage_location)
    root = svc.settings.home / "scratch" / f"copy-{uuid.uuid4().hex}" if remote else Path(info.storage_location)
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        if remote:
            fs, base = svc.settings.storage.fs("volumes"), svc.settings.storage.volume_relative(info.storage_location)
            keep = _is_on(params, "OVERWRITE_OR_IGNORE") or _is_on(params, "APPEND")
            if "PARTITION_BY" in params and not keep and not _is_on(params, "OVERWRITE") and fs.is_dir(f"{base}/{rel}"):
                raise BadRequest(f"Folder '{path}' is not empty; add OVERWRITE true to replace it")
        bound.volume_dirs.append(root.as_posix())
        real = target.as_posix().replace("'", "''")
        rows = svc._run_bound(
            bound, f"COPY ({bound.tree.sql(dialect='duckdb')}) TO '{real}'" + (f" ({options})" if options else "")
        )
        if remote:
            if _is_on(params, "OVERWRITE") and fs.is_dir(f"{base}/{rel}"):
                fs.rmtree(f"{base}/{rel}")
            for f in sorted(x for x in root.rglob("*") if x.is_file()):
                fs.write_bytes(f"{base}/{f.relative_to(root).as_posix()}", f.read_bytes())
    finally:
        if remote:
            shutil.rmtree(root, ignore_errors=True)
    n = int(rows[0][0]) if rows else 0
    svc.store.add_lineage(bound.sources, f"volume:{info.full_name}", etype, eid)
    svc.store.audit(p.name, "WRITE_VOLUME", info.full_name, detail={"path": rel, "rows": n})
    return QueryResult(statement_type="COPY", rows_affected=n, message=f"{n} row(s) written to {path}")
