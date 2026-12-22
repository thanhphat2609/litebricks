"""The SQL engine (DuckDB). Start reading at ``service.py``."""

from .results import Ctx, Frame, QueryResult, _json_safe
from .service import SqlService

__all__ = ["Ctx", "Frame", "QueryResult", "SqlService", "_json_safe"]
