"""Parameters in SQL cells: ``WHERE day = :run_date``. In Python cells they are the dictionary ``params``."""
from __future__ import annotations

import re
from typing import Any

from ..errors import BadRequest

# Text that is skipped, then a parameter. A ":" after a letter, digit, quote, bracket or ":" is something else (casts, slices, structs).
_TOKEN = re.compile(r"""(?P<skip>--[^\n]*|/\*.*?\*/|"(?:[^"]|"")*")"""
                    r"""|(?P<text>'(?:[^']|'')*')"""
                    r"""|(?<![\w:\]'")}]):(?P<name>[A-Za-z_]\w*)""", re.S)
_IN_PATH = re.compile(r":([A-Za-z_]\w*)")


def literal(value: Any, backslash: bool = False) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return repr(value)
    text = str(value).replace("'", "''")
    return "'" + (text.replace("\\", "\\\\") if backslash else text) + "'"


def fill(sql: str, params: dict[str, Any], backslash: bool = False) -> str:
    """Replace ``:name`` by its value as a safe literal. Inside a ``'/Volumes/...'`` path the plain value is put in."""
    def one(m: re.Match) -> str:
        if m["skip"]:
            return m[0]
        if m["text"]:
            if not m["text"].lower().startswith("'/volumes/"):
                return m[0]
            return _IN_PATH.sub(lambda x: str(params[x[1]]).replace("'", "''") if x[1] in params else x[0], m[0])
        if m["name"] not in params:
            raise BadRequest(f"Parameter '{m['name']}' has no value. Set it on the job, or in a Python cell above: "
                             f"params.setdefault(\"{m['name']}\", \"...\")")
        return literal(params[m["name"]], backslash)
    return _TOKEN.sub(one, sql)
