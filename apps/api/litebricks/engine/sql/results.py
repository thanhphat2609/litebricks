"""What a statement returns, and what is kept between statements and cells."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pyarrow as pa
from sqlglot import exp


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
    earlier: list[QueryResult] = field(default_factory=list)  # of the statements before the last one

    def to_dict(self) -> dict:
        return {
            "query_id": self.query_id,
            "statement_type": self.statement_type,
            "columns": self.columns,
            "rows": self.rows,
            "row_count": self.row_count,
            "truncated": self.truncated,
            "message": self.message,
            "rows_affected": self.rows_affected,
            "duration_ms": self.duration_ms,
            "session": self.session,
            "earlier": [r.to_dict() for r in self.earlier],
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
    frames: dict[str, Frame] = field(default_factory=dict)  # lower-case name -> frame; they win over tables
    keep: bool = False  # keep the full result of a query in ``result``, not only the rows shown
    result: pa.Table | None = None
    sources: list[str] = field(default_factory=list)  # tables read by the last query


@dataclass
class _Bound:
    tree: exp.Expression
    datasets: dict[str, Any]
    sources: list[str]
    volume_dirs: list[str]


@dataclass
class _BindState:
    datasets: dict[str, Any] = field(default_factory=dict)
    aliases: dict[tuple, str] = field(default_factory=dict)
    sources: list[str] = field(default_factory=list)
    volume_dirs: list[str] = field(default_factory=list)
