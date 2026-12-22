"""The notebook file: plain text in the ``# %%`` cell format, so it is easy to read and to compare in git.

    # %% [sql] orders                 a SQL cell on DuckDB; its result is called "orders" in later cells
    # SELECT * FROM an.silver.orders

    # %% [sql shop_mysql] customers   a SQL cell that runs in the database of the connection "shop_mysql"
    # SELECT * FROM customers

    # %% [check] no_negative_amounts   a data check: SQL that lists bad rows; any row fails the notebook
    # SELECT * FROM an.silver.orders WHERE amount < 0

    # %% [python]                     a Python cell
    top = orders.group_by("customer_id").len()

    # %% [markdown]
    # Some notes

SQL and text are comments, so the file stays valid Python. Notebook files end in ``.nb.py``.
"""
from __future__ import annotations

import keyword
import re
from dataclasses import asdict, dataclass

from ..errors import BadRequest

SUFFIX = ".nb.py"
KINDS = ("sql", "check", "python", "markdown")
_HEAD = re.compile(r"^# %%(?:\s*\[\s*(\w+)(?:\s+(\w+))?\s*\])?\s*(.*?)\s*$")
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass
class Cell:
    kind: str
    source: str
    name: str | None = None             # SQL: the name of the result; check: what is checked
    connection: str | None = None       # SQL only: run in this external database

    def __post_init__(self) -> None:
        self.source = (self.source or "").replace("\r\n", "\n").strip("\n")
        self.name, self.connection = self.name or None, self.connection or None
        if self.kind not in KINDS:
            raise BadRequest(f"Unknown cell type '{self.kind}'; use {', '.join(KINDS)}")
        if self.kind not in ("sql", "check") and self.name or self.kind != "sql" and self.connection:
            raise BadRequest("Only SQL cells have a result name or a connection")
        if self.name and (not _NAME.match(self.name) or keyword.iskeyword(self.name) or self.name.startswith("__")):
            raise BadRequest(f"Invalid result name '{self.name}': use letters, digits and '_', starting with a letter")
        if self.connection and not re.fullmatch(r"\w+", self.connection):
            raise BadRequest(f"Invalid connection name '{self.connection}'")

    def to_dict(self) -> dict:
        return asdict(self)


def is_notebook(path: str) -> bool:
    return path.lower().endswith(SUFFIX)


def _uncomment(line: str) -> str:
    return line[2:] if line.startswith("# ") else line[1:] if line.startswith("#") else line


def parse(text: str) -> list[Cell]:
    cells: list[Cell] = []
    head: tuple[str, str | None, str | None] = ("python", None, None)
    lines: list[str] = []

    def close() -> None:
        kind, name, connection = head
        body = lines if kind == "python" else [_uncomment(x) for x in lines]
        source = "\n".join(body).strip("\n")
        if started or source.strip():       # text before the first "# %%" is a cell only when there is some
            cells.append(Cell(kind, source, name, connection))

    started = False
    for no, line in enumerate((text or "").replace("\r\n", "\n").split("\n"), 1):
        m = _HEAD.match(line)
        if not m:
            lines.append(line)
            continue
        close()
        started, lines = True, []
        kind, connection, name = (m.group(1) or "python").lower(), m.group(2), m.group(3) or None
        kind = {"md": "markdown", "py": "python"}.get(kind, kind)
        if kind not in KINDS:
            raise BadRequest(f"Line {no}: unknown cell type '{kind}'; use {', '.join(KINDS)}")
        head = (kind, name if kind in ("sql", "check") else None, connection if kind == "sql" else None)
    close()
    return cells


def dump(cells: list[Cell]) -> str:
    out = []
    for c in cells:
        tag = c.kind + (f" {c.connection}" if c.connection else "")
        head = f"# %% [{tag}]" + (f" {c.name}" if c.name else "")
        body = c.source if c.kind == "python" else "\n".join(f"# {x}".rstrip() for x in c.source.split("\n"))
        out.append(f"{head}\n{body}\n" if c.source else f"{head}\n")
    return "\n".join(out)
