"""Runs the cells of one notebook: SQL on DuckDB, Python with Polars, and both see each other's results by name.

* A named SQL cell puts its result into Python as a ``polars.LazyFrame``.
* SQL can read every Polars frame that exists in Python by its name, before it looks for a table with that name.
* Parameters are the dictionary ``params`` in Python and ``:name`` in SQL. ``run_date`` is always there.
* Tables are read and written in SQL only, so permissions and lineage work without a library in the user's code.
"""
from __future__ import annotations

import ast
import json
import linecache
import sys
import traceback
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from typing import TYPE_CHECKING, Any, Callable

import polars as pl
import pyarrow as pa

from ..engine.sql import Ctx, Frame, QueryResult, _json_safe
from ..errors import BadRequest, LiteBricksError
from .format import Cell
from .params import fill

if TYPE_CHECKING:
    from ..runtime import Runtime

SHOWN_ROWS = 1000
FRAMES = (pl.DataFrame, pl.LazyFrame, pa.Table)
Emit = Callable[[dict], None]


class CellError(Exception):
    """A cell failed; the message is ready to show to the user."""


class _Out:
    """Stands in for stdout and stderr while a Python cell runs."""
    encoding = "utf-8"

    def __init__(self, emit: Emit):
        self.emit = emit

    def write(self, text: str) -> int:
        if text:
            self.emit({"type": "text", "text": text})
        return len(text)

    def flush(self) -> None: ...
    def isatty(self) -> bool: return False


def engine_of(cell: Cell, rt: "Runtime | None" = None) -> str:
    """Shown next to every cell and on job runs: which engine runs it."""
    if cell.kind == "python":
        return "Polars"
    if cell.connection and rt is not None:
        row = rt.store.query_one("SELECT connection_type t FROM connections WHERE name=?", (cell.connection.lower(),))
        return {"mysql": "MySQL", "postgres": "PostgreSQL", "sqlserver": "SQL Server", "sqlite": "SQLite"}.get(
            row["t"] if row else "", cell.connection)
    return "DuckDB"


class NotebookRunner:
    def __init__(self, rt: "Runtime", user: str, entity_type: str = "NOTEBOOK", entity_id: str | None = None,
                 path: str | None = None, params: dict[str, Any] | None = None):
        self.path = path
        self.rt, self.user = rt, user
        self.entity = (entity_type, entity_id)
        p = rt.principal(user)
        self.ctx = Ctx(rt.databases.ensure(p), "default" if p.is_admin else "raw")
        self.vars: dict[str, Any] = {"__name__": "__main__", "__builtins__": __builtins__,
                                     "params": {"run_date": date.today().isoformat(), **(params or {})}}
        self.on_check: Callable[[str, int], None] = lambda name, bad_rows: None
        self.sources: dict[str, list[str]] = {}     # variable -> tables its data came from (for lineage)
        self.count = 0

    # ================================================================== entry point
    def run(self, cell: Cell, emit: Emit, label: str | None = None) -> None:
        """Run one cell; results go to ``emit``. Raises CellError when it fails."""
        if cell.kind == "markdown" or not cell.source.strip():
            return
        self.count += 1
        self.rt.store.origin = (self.path, cell.name or label)      # lineage points to this cell
        try:
            if cell.kind == "python":
                self._python(cell.source, emit)
            elif cell.connection:
                self._remote(cell, emit)
            elif cell.kind == "check":
                self._check(cell, emit)
            else:
                self._sql(cell, emit)
        except LiteBricksError as e:
            raise CellError(str(e)) from None

    # ================================================================== SQL
    def _frames(self) -> dict[str, Frame]:
        return {k.lower(): Frame(v, self.sources.get(k, [])) for k, v in self.vars.items() if isinstance(v, FRAMES)}

    def _params(self) -> dict[str, Any]:
        params = self.vars.get("params")
        return params if isinstance(params, dict) else {}

    def _execute(self, sql: str, keep: bool) -> QueryResult:
        self.ctx.frames, self.ctx.keep = self._frames(), keep
        p = self.rt.principal(self.user)            # read again each time: a revoked right counts at once
        return self.rt.sql.execute(p, fill(sql, self._params()), limit=SHOWN_ROWS, entity_type=self.entity[0],
                                   entity_id=self.entity[1], ctx=self.ctx)

    def _sql(self, cell: Cell, emit: Emit) -> None:
        r = self._execute(cell.source, bool(cell.name))
        if cell.name:
            if self.ctx.result is None:
                raise BadRequest(f"The cell is named '{cell.name}', so its last statement must be a SELECT")
            self._keep(cell.name, pl.from_arrow(self.ctx.result), self.ctx.sources)
            self.ctx.result = None
        if r.columns:
            emit({"type": "table", "columns": r.columns, "rows": r.rows, "truncated": r.truncated})
        elif r.message:
            emit({"type": "message", "text": r.message})

    def _check(self, cell: Cell, emit: Emit) -> None:
        """A check is a query for bad rows: it passes when there are none."""
        r = self._execute(cell.source, True)
        if self.ctx.result is None:
            raise BadRequest("A check must be a SELECT that returns the bad rows")
        bad, self.ctx.result = self.ctx.result.num_rows, None
        name = cell.name or "check"
        self.on_check(name, bad)
        if bad:
            emit({"type": "table", "columns": r.columns, "rows": r.rows, "truncated": r.truncated})
            raise CellError(f"Check '{name}' failed: {bad} bad row{'' if bad == 1 else 's'}")
        emit({"type": "message", "text": f"Check '{name}' passed: no bad rows"})

    def _remote(self, cell: Cell, emit: Emit) -> None:
        handle = self.rt.connections.open(self.rt.principal(self.user), cell.connection)
        df = handle.read(fill(cell.source, self._params(), backslash=handle.type == "mysql").strip().rstrip(";"))
        if cell.name:
            self._keep(cell.name, df, [f"connection:{handle.name}"])
        self._show(df, emit)

    def _keep(self, name: str, df: pl.DataFrame, sources: list[str]) -> None:
        self.vars[name] = df.lazy()
        self.sources[name] = list(dict.fromkeys(sources))

    # ================================================================== Python
    def _python(self, source: str, emit: Emit) -> None:
        filename = f"<cell {self.count}>"
        linecache.cache[filename] = (len(source), None, [x + "\n" for x in source.split("\n")], filename)
        self.vars["display"] = lambda *values: [self._show(v, emit) for v in values] and None
        before = {k: id(v) for k, v in self.vars.items()}
        out = _Out(emit)
        try:
            tree = ast.parse(source, filename)
            last = tree.body.pop() if tree.body and isinstance(tree.body[-1], ast.Expr) else None
            with redirect_stdout(out), redirect_stderr(out):
                exec(compile(tree, filename, "exec"), self.vars)
                if last is not None:
                    value = eval(compile(ast.Expression(last.value), filename, "eval"), self.vars)
                    if value is not None:
                        self._show(value, emit)
        except SystemExit as e:
            if e.code not in (None, 0):
                raise CellError(f"The cell called exit({e.code!r})") from None
        except KeyboardInterrupt:
            raise
        except BaseException as e:  # noqa: BLE001 - user code may raise anything
            raise CellError(self._trace(e)) from None
        finally:
            self._track(source, before)

    def _track(self, source: str, before: dict[str, int]) -> None:
        """New frames come from every frame that the cell mentions."""
        try:
            used = {n.id for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Name)}
        except SyntaxError:
            return
        sources = list(dict.fromkeys(s for name in used for s in self.sources.get(name, [])))
        for k, v in self.vars.items():
            if isinstance(v, FRAMES) and before.get(k) != id(v):
                self.sources[k] = sources

    @staticmethod
    def _trace(e: BaseException) -> str:
        """The traceback from the user's cell on, without the frames of LiteBricks."""
        if isinstance(e, SyntaxError):
            return "".join(traceback.format_exception_only(e)).strip()
        tb = e.__traceback__
        while tb is not None and not tb.tb_frame.f_code.co_filename.startswith("<cell"):
            tb = tb.tb_next
        return "".join(traceback.format_exception(type(e), e, tb)).strip()

    # ================================================================== showing values
    @staticmethod
    def _show(value: Any, emit: Emit) -> None:
        more = False
        if isinstance(value, pl.LazyFrame):
            value = value.head(SHOWN_ROWS + 1).collect()
            value, more = value.head(SHOWN_ROWS), value.height > SHOWN_ROWS
        elif isinstance(value, pa.Table):
            value = pl.from_arrow(value.slice(0, SHOWN_ROWS + 1))
        elif isinstance(value, pl.Series):
            value = value.to_frame(value.name or "value")
        if not isinstance(value, pl.DataFrame):
            emit({"type": "text", "text": f"{value if isinstance(value, str) else repr(value)}\n"})
            return
        more = more or value.height > SHOWN_ROWS
        head = value.head(SHOWN_ROWS)
        emit({"type": "table", "columns": [{"name": n, "type": str(t)} for n, t in head.schema.items()],
              "rows": [[_json_safe(v.to_list() if isinstance(v, pl.Series) else v) for v in r] for r in head.rows()],
              "truncated": more})


# ====================================================================== as a job task
def _as_text(out: dict) -> str:
    if out["type"] != "table":
        return out["text"] if out["text"].endswith("\n") else out["text"] + "\n"
    cols, rows = [c["name"] for c in out["columns"]], out["rows"][:20]
    cells = [cols, *[["" if v is None else str(v)[:60] for v in r] for r in rows]]
    width = [max(len(r[i]) for r in cells) for i in range(len(cols))]
    lines = ["  ".join(v.ljust(w) for v, w in zip(r, width, strict=True)).rstrip() for r in cells]
    extra = f"... {len(out['rows']) - 20} more row(s)\n" if len(out["rows"]) > 20 else ""
    return "\n".join([lines[0], "  ".join("-" * w for w in width), *lines[1:]]) + "\n" + extra


def main(path: str) -> int:
    """``python -m litebricks.notebooks.runner file.nb.py``: run the whole notebook, printing results to the task log."""
    import os
    from pathlib import Path

    from ..runtime import Runtime
    from .format import parse
    cells = parse(Path(path).read_text(encoding="utf-8"))
    rt = Runtime.open(os.environ.get("LITEBRICKS_HOME"), query_timeout_seconds=24 * 3600)      # the task has its own time limit
    run_id = os.environ.get("LITEBRICKS_RUN_ID")
    runner = NotebookRunner(rt, os.environ.get("LITEBRICKS_PRINCIPAL", "admin"), "JOB" if run_id else "NOTEBOOK", run_id,
                            os.environ.get("LITEBRICKS_FILE"), json.loads(os.environ.get("LITEBRICKS_PARAMS") or "{}"))
    if run_id:
        task = os.environ["LITEBRICKS_TASK_KEY"]
        runner.on_check = lambda name, bad: rt.jobs.queue.note_check(run_id, task, name, bad)
    stdout = sys.stdout

    def emit(out: dict) -> None:
        stdout.write(_as_text(out) if out["type"] == "table" else out["text"] + ("\n" if out["type"] == "message" else ""))
        stdout.flush()

    for no, cell in enumerate(cells, 1):
        if cell.kind == "markdown" or not cell.source.strip():
            continue
        print(f"\n--- cell {no} | {engine_of(cell, rt)}" + (f" | {cell.name}" if cell.name else ""), flush=True)
        try:
            runner.run(cell, emit, str(no))
        except CellError as e:
            print(f"\nCell {no} failed:\n{e}", flush=True)
            return 1
    rt.close()
    return 0


if __name__ == "__main__":
    sys.path[0] = __import__("os").path.dirname(__import__("os").path.abspath(sys.argv[1]))    # import helpers next to the notebook
    sys.exit(main(sys.argv[1]))
