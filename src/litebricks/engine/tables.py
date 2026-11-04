"""Table data access: Polars / Arrow <-> Delta, with catalog permission checks and registration."""
from __future__ import annotations

import warnings
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Iterable

import polars as pl
import pyarrow as pa
import pyarrow.dataset as pads
from deltalake import DeltaTable, write_deltalake

from ..catalog.models import Principal, TableInfo
from ..errors import AlreadyExists, BadRequest, NotFound

if TYPE_CHECKING:
    from ..runtime import Runtime

WRITE_MODES = ("append", "overwrite", "error", "ignore")


def to_arrow(data: Any) -> pa.Table:
    """Accept Polars (eager/lazy), Arrow tables/readers or pandas and return a pyarrow Table."""
    if isinstance(data, pl.LazyFrame):
        data = data.collect()
    if isinstance(data, pl.DataFrame):
        return _normalize_arrow(data.to_arrow())
    if isinstance(data, pa.Table):
        return _normalize_arrow(data)
    if isinstance(data, pa.RecordBatchReader):
        return _normalize_arrow(data.read_all())
    if hasattr(data, "to_arrow"):
        return _normalize_arrow(data.to_arrow())
    try:  # pandas
        return _normalize_arrow(pa.Table.from_pandas(data, preserve_index=False))
    except Exception as e:  # noqa: BLE001
        raise BadRequest(f"Cannot write object of type {type(data).__name__}: {e}") from None


def _normalize_arrow(t: pa.Table) -> pa.Table:
    """Delta has no 'large_*' / view types; cast so schemas stay stable across engines."""
    fields = []
    for f in t.schema:
        typ = f.type
        if pa.types.is_large_string(typ) or pa.types.is_string_view(typ):
            typ = pa.string()
        elif pa.types.is_large_binary(typ) or pa.types.is_binary_view(typ):
            typ = pa.binary()
        elif pa.types.is_timestamp(typ) and typ.unit == "ns":  # Delta timestamps are microseconds; DB drivers return ns
            typ = pa.timestamp("us", tz=typ.tz)
        fields.append(pa.field(f.name, typ, f.nullable))
    new = pa.schema(fields)
    return t if new.equals(t.schema) else t.cast(new, safe=False)


class TableService:
    def __init__(self, rt: "Runtime"):
        self.rt = rt
        self.catalog = rt.catalog
        self.store = rt.store

    # ------------------------------------------------------------------ helpers
    @property
    def _opts(self) -> dict[str, str] | None:
        return self.rt.settings.storage.options

    def _path(self, info: TableInfo) -> str:
        if info.table_type == "VIEW" or not info.storage_location:
            raise BadRequest(f"'{info.full_name}' is a view and has no storage")
        return info.storage_location

    def open_delta(self, info: TableInfo, version: int | str | None = None) -> DeltaTable:
        """UNCHECKED. Open the Delta table for an already-authorised TableInfo."""
        path = self._path(info)
        try:
            dt = DeltaTable(path, storage_options=self._opts)
        except Exception as e:  # noqa: BLE001
            raise NotFound(f"Delta data for '{info.full_name}' is missing or corrupt at {path}: {e}") from None
        if version is not None:
            if isinstance(version, str):
                ts = _parse_ts(version)
                dt.load_as_version(ts)
            else:
                dt.load_as_version(int(version))
        return dt

    def arrow_dataset(self, info: TableInfo, version: int | str | None = None) -> pads.Dataset:
        """UNCHECKED lazy Arrow dataset (filter/projection pushdown) for the SQL engine."""
        dt = self.open_delta(info, version)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            return dt.to_pyarrow_dataset()

    def _select_access(self, p: Principal, full_name: str) -> TableInfo:
        ev = self.catalog.authz(p)
        c, s, _ = full_name.split(".")
        ev.require_usage(c, s)
        info = self.catalog.find_table(full_name)
        ev.require("SELECT", "TABLE", info.full_name)
        return info

    def _modify_access(self, p: Principal, full_name: str) -> TableInfo:
        ev = self.catalog.authz(p)
        c, s, _ = full_name.split(".")
        ev.require_usage(c, s)
        info = self.catalog.find_table(full_name)
        ev.require("MODIFY", "TABLE", info.full_name)
        if info.table_type == "VIEW":
            raise BadRequest(f"'{info.full_name}' is a view and cannot be modified")
        return info

    def _norm(self, full_name: str) -> str:
        from ..catalog.service import split_name
        return ".".join(split_name(full_name, 3, "table"))

    # ------------------------------------------------------------------ create / write
    def create_table(self, p: Principal, full_name: str, schema: pa.Schema, comment: str | None = None,
                     if_not_exists: bool = False, external_location: str | None = None) -> TableInfo:
        fn = self._norm(full_name)
        try:
            info = self.catalog.register_table(
                p, fn, "EXTERNAL" if external_location else "MANAGED",
                storage_location=external_location, comment=comment)
        except AlreadyExists:
            if if_not_exists:
                return self.catalog.find_table(fn)
            raise
        try:
            if external_location and self.rt.settings.storage.is_delta(info.storage_location):
                return info  # adopt existing Delta table as-is
            DeltaTable.create(info.storage_location, schema=_normalize_schema(schema), mode="error",
                              storage_options=self._opts)
        except Exception:
            self.catalog.unregister_table(Principal.system(), fn)
            if info.table_type == "MANAGED":
                self.rt.settings.storage.rm_managed(info.storage_location)
            raise
        return info

    def write(self, p: Principal, full_name: str, data: Any, mode: str = "append",
              overwrite_schema: bool = False, sources: Iterable[str] = (),
              entity_type: str = "SDK", entity_id: str | None = None,
              comment: str | None = None) -> dict:
        """Write data to a managed table, creating it if needed. Returns {'rows': n, 'version': v, 'created': bool}."""
        if mode not in WRITE_MODES:
            raise BadRequest(f"mode must be one of {WRITE_MODES}")
        fn = self._norm(full_name)
        table = to_arrow(data)
        c, s, _ = fn.split(".")
        ev = self.catalog.authz(p)
        exists = self.store.query_one(
            "SELECT 1 FROM tables WHERE catalog=? AND schema_name=? AND name=?", (c, s, fn.split(".")[2])) is not None
        created = False
        if exists:
            if mode == "error":
                ev.require_usage(c, s)
                raise AlreadyExists(f"Table '{fn}' already exists (mode='error')")
            info = self._modify_access(p, fn)
            if mode == "ignore":
                return {"rows": 0, "version": self.open_delta(info).version(), "created": False}
            try:
                write_deltalake(
                    self._path(info), table,
                    mode="overwrite" if mode == "overwrite" else "append",
                    schema_mode="overwrite" if (mode == "overwrite" and overwrite_schema) else None,
                    storage_options=self._opts,
                )
            except Exception as e:  # noqa: BLE001
                raise BadRequest(f"Write to '{fn}' failed: {e}") from None
        else:
            info = self.catalog.register_table(p, fn, "MANAGED", comment=comment)
            created = True
            try:
                write_deltalake(info.storage_location, table, mode="error", storage_options=self._opts)
            except Exception as e:  # noqa: BLE001
                self.catalog.unregister_table(Principal.system(), fn)
                self.rt.settings.storage.rm_managed(info.storage_location)
                raise BadRequest(f"Creating '{fn}' failed: {e}") from None
        self.catalog.touch_table(fn)
        if sources or entity_type == "JOB":   # a job's write is always recorded for the run lineage view
            self.store.add_lineage(sources, fn, entity_type, entity_id)
        self.store.audit(p.name, "WRITE_TABLE", fn, detail={"mode": mode, "rows": table.num_rows})
        return {"rows": table.num_rows, "version": self.open_delta(info).version(), "created": created}

    # ------------------------------------------------------------------ read
    def scan(self, p: Principal, full_name: str, version: int | str | None = None) -> pl.LazyFrame:
        info = self._select_access(p, self._norm(full_name))
        if info.table_type == "VIEW":
            raise BadRequest(f"'{info.full_name}' is a view; read it with sql()")
        path = self._path(info)
        self.open_delta(info, version)  # validates existence/version early with clear errors
        if isinstance(version, str):
            version = self.open_delta(info, version).version()
        return pl.scan_delta(path, version=version, storage_options=self._opts)

    def read(self, p: Principal, full_name: str, version: int | str | None = None,
             limit: int | None = None) -> pl.DataFrame:
        lf = self.scan(p, full_name, version)
        return (lf.head(limit) if limit is not None else lf).collect()

    # ------------------------------------------------------------------ metadata
    def describe(self, p: Principal, full_name: str) -> dict:
        info = self._select_access(p, self._norm(full_name))
        base = info.model_dump()
        if info.table_type == "VIEW":
            return {**base, "columns": [], "version": None}
        dt = self.open_delta(info)
        schema = pa.schema(dt.schema().to_arrow())
        add_actions = pa.table(dt.get_add_actions(flatten=True)).to_pydict()
        sizes = add_actions.get("size_bytes", [])
        meta = dt.metadata()
        return {
            **base,
            "columns": [{"name": f.name, "type": sql_type(f.type), "nullable": f.nullable,
                         "position": i} for i, f in enumerate(schema)],
            "version": dt.version(),
            "num_files": len(sizes),
            "size_bytes": int(sum(sizes)),
            "partition_columns": list(meta.partition_columns),
            "properties": dict(meta.configuration),
        }

    def history(self, p: Principal, full_name: str, limit: int = 50) -> list[dict]:
        info = self._select_access(p, self._norm(full_name))
        out = []
        for h in self.open_delta(info).history(limit=limit):
            ts = h.get("timestamp")
            out.append({
                "version": h.get("version"),
                "timestamp": datetime.fromtimestamp(ts / 1000, tz=timezone.utc).isoformat(timespec="seconds")
                if isinstance(ts, (int, float)) else ts,
                "operation": h.get("operation"),
                "parameters": h.get("operationParameters"),
                "metrics": h.get("operationMetrics"),
            })
        return out

    # ------------------------------------------------------------------ mutation
    def drop(self, p: Principal, full_name: str) -> None:
        info = self.catalog.unregister_table(p, self._norm(full_name))
        if info.table_type == "MANAGED":
            self.rt.settings.storage.rm_managed(info.storage_location)

    def delete_where(self, p: Principal, full_name: str, predicate: str | None) -> dict:
        info = self._modify_access(p, self._norm(full_name))
        self.catalog.authz(p).require("SELECT", "TABLE", info.full_name)
        dt = self.open_delta(info)
        m = dt.delete(predicate) if predicate else dt.delete()
        self.catalog.touch_table(info.full_name)
        self.store.audit(p.name, "DELETE_ROWS", info.full_name, detail={"predicate": predicate})
        return {"rows": int(m.get("num_deleted_rows", 0)), "version": dt.version()}

    def update_where(self, p: Principal, full_name: str, updates: dict[str, str],
                     predicate: str | None) -> dict:
        info = self._modify_access(p, self._norm(full_name))
        self.catalog.authz(p).require("SELECT", "TABLE", info.full_name)
        dt = self.open_delta(info)
        m = dt.update(updates=updates, predicate=predicate)
        self.catalog.touch_table(info.full_name)
        self.store.audit(p.name, "UPDATE_ROWS", info.full_name, detail={"predicate": predicate})
        return {"rows": int(m.get("num_updated_rows", 0)), "version": dt.version()}

    def restore(self, p: Principal, full_name: str, version: int | str) -> dict:
        info = self._modify_access(p, self._norm(full_name))
        dt = self.open_delta(info)
        target = _parse_ts(version) if isinstance(version, str) else int(version)
        dt.restore(target)
        self.catalog.touch_table(info.full_name)
        self.store.audit(p.name, "RESTORE_TABLE", info.full_name, detail={"to": str(version)})
        return {"version": dt.version()}

    def optimize(self, p: Principal, full_name: str) -> dict:
        info = self._modify_access(p, self._norm(full_name))
        m = self.open_delta(info).optimize.compact()
        self.store.audit(p.name, "OPTIMIZE", info.full_name)
        return {k: v for k, v in m.items() if isinstance(v, (int, float))}

    def vacuum(self, p: Principal, full_name: str, retention_hours: int = 168, dry_run: bool = False) -> dict:
        info = self._modify_access(p, self._norm(full_name))
        files = self.open_delta(info).vacuum(retention_hours=retention_hours, dry_run=dry_run,
                                             enforce_retention_duration=True)
        self.store.audit(p.name, "VACUUM", info.full_name, detail={"files": len(files), "dry_run": dry_run})
        return {"files": len(files), "dry_run": dry_run}


# ---------------------------------------------------------------------- module helpers
def sql_type(t: pa.DataType) -> str:
    """Arrow type -> the SQL spelling users expect (BIGINT, STRING, DECIMAL(10,2), ARRAY<INT> ...)."""
    if pa.types.is_boolean(t):
        return "BOOLEAN"
    if pa.types.is_int8(t) or pa.types.is_uint8(t):
        return "TINYINT"
    if pa.types.is_int16(t) or pa.types.is_uint8(t):
        return "SMALLINT"
    if pa.types.is_int32(t) or pa.types.is_uint16(t):
        return "INT"
    if pa.types.is_integer(t):
        return "BIGINT"
    if pa.types.is_float16(t) or pa.types.is_float32(t):
        return "FLOAT"
    if pa.types.is_float64(t):
        return "DOUBLE"
    if pa.types.is_decimal(t):
        return f"DECIMAL({t.precision},{t.scale})"
    if pa.types.is_string(t) or pa.types.is_large_string(t):
        return "STRING"
    if pa.types.is_binary(t) or pa.types.is_large_binary(t):
        return "BINARY"
    if pa.types.is_date(t):
        return "DATE"
    if pa.types.is_timestamp(t):
        return "TIMESTAMP" if t.tz else "TIMESTAMP_NTZ"
    if pa.types.is_list(t) or pa.types.is_large_list(t):
        return f"ARRAY<{sql_type(t.value_type)}>"
    if pa.types.is_struct(t):
        return "STRUCT<" + ", ".join(f"{f.name}: {sql_type(f.type)}" for f in t) + ">"
    if pa.types.is_map(t):
        return f"MAP<{sql_type(t.key_type)}, {sql_type(t.item_type)}>"
    return str(t).upper()


def _normalize_schema(schema: pa.Schema) -> pa.Schema:
    return _normalize_arrow(schema.empty_table()).schema


def _parse_ts(value: str) -> datetime:
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        raise BadRequest(f"Invalid timestamp '{value}'; use ISO-8601, e.g. 2024-01-31T12:00:00Z") from None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
