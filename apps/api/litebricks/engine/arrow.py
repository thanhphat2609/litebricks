"""Data types: brings Polars, Arrow and pandas data to the types that Delta can store."""

from __future__ import annotations

from typing import Any

import polars as pl
import pyarrow as pa

from ..errors import BadRequest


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
