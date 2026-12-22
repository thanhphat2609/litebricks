"""The SQL engine (DuckDB). Start reading at ``service.py``."""

from .results import Ctx, Frame, QueryResult
from .service import SqlService

__all__ = ["Ctx", "Frame", "QueryResult", "SqlService"]
