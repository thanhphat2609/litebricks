"""Runs the cells of one notebook: SQL on DuckDB, Python with Polars, and both see each other's results by name.

* Python cells run in a process or container of their own (``sandbox/``); this process holds the storage key.
* A named SQL cell puts its result into Python as a ``polars.LazyFrame``.
* SQL can read every Polars frame that exists in Python by its name, before it looks for a table with that name.
* Parameters are the dictionary ``params`` in Python and ``:name`` in SQL. ``run_date`` is always there.
* Tables are read and written in SQL only, so permissions and lineage work without a library in the user's code.
"""

from __future__ import annotations

import ast
import json
import sys
from collections.abc import Callable
from datetime import date
from functools import cached_property
from typing import TYPE_CHECKING, Any

import polars as pl

from ..engine.sql import Ctx, Frame, QueryResult
from ..errors import BadRequest, LiteBricksError
from ..jobs.memory import peak
from ..sandbox.child import table_of
from ..sandbox.client import Died, Sandbox, Stopped
from .format import Cell
from .output import Emit, _as_text
from .params import fill

if TYPE_CHECKING:
    from ..runtime import Runtime

SHOWN_ROWS = 1000


class CellError(Exception):
    """A cell failed; the message is ready to show to the user."""


def engine_of(cell: Cell, rt: Runtime | None = None) -> str:
    """Shown next to every cell and on job runs: which engine runs it."""
    if cell.kind == "python":
        return "Polars"
    if cell.connection and rt is not None:
        row = rt.store.query_one("SELECT connection_type t FROM connections WHERE name=?", (cell.connection.lower(),))
        return {"mysql": "MySQL", "postgres": "PostgreSQL", "sqlserver": "SQL Server", "sqlite": "SQLite"}.get(
            row["t"] if row else "", cell.connection
        )
    return "DuckDB"


class _PythonFrame(Frame):
    """A frame that lives in Python; ``data`` brings it here."""

    def __init__(self, runner: NotebookRunner, name: str):
        self.runner, self.name, self.sources = runner, name, runner.sources.get(name, [])

    @cached_property
    def data(self) -> pl.DataFrame:
        try:
            return self.runner.sandbox.fetch(self.name)
        except Stopped:
            raise KeyboardInterrupt from None
        except Died as e:
            raise BadRequest(str(e)) from None


class NotebookRunner:
    def __init__(
        self,
        rt: Runtime,
        user: str,
        entity_type: str = "NOTEBOOK",
        entity_id: str | None = None,
        path: str | None = None,
        params: dict[str, Any] | None = None,
        folder: str | None = None,
    ):
        self.path = path
        self.rt, self.user = rt, user
        self.entity = (entity_type, entity_id)
        p = rt.principal(user)
        self.ctx = Ctx(rt.databases.ensure(p), "default" if p.is_admin else "raw")
        self.params: dict[str, Any] = {"run_date": date.today().isoformat(), **(params or {})}
        self.folder = folder  # the notebook's folder on this disk, for helper files
        self.sandbox: Sandbox | None = None  # started by the first Python cell
        self.results: dict[str, pl.DataFrame] = {}  # results of SQL cells that Python does not have yet
        self.frames: set[str] = set()  # names of the frames in Python
        self.python_memory: int | None = None  # the most that Python used, in bytes
        self.on_check: Callable[[str, int], None] = lambda name, bad_rows: None
        self.sources: dict[str, list[str]] = {}  # variable -> tables its data came from (for lineage)

    # ================================================================== entry point
    def run(self, cell: Cell, emit: Emit, label: str | None = None) -> None:
        """Run one cell; results go to ``emit``. Raises CellError when it fails."""
        if cell.kind == "markdown" or not cell.source.strip():
            return
        self.rt.store.origin = (self.path, cell.name or label)  # lineage points to this cell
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
        """Every frame by its name. Those in Python are copied to us only when a statement reads them."""
        frames: dict[str, Frame] = {}
        for k in self.frames:
            frames[k.lower()] = _PythonFrame(self, k)
        for k, df in self.results.items():
            frames[k.lower()] = Frame(df, self.sources.get(k, []))
        return frames

    def _execute(self, sql: str, keep: bool) -> QueryResult:
        self.ctx.frames, self.ctx.keep = self._frames(), keep
        p = self.rt.principal(self.user)  # read again each time: a revoked right counts at once
        return self.rt.sql.execute(
            p,
            fill(sql, self.params),
            limit=SHOWN_ROWS,
            entity_type=self.entity[0],
            entity_id=self.entity[1],
            ctx=self.ctx,
        )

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
        df = handle.read(fill(cell.source, self.params, backslash=handle.type == "mysql").strip().rstrip(";"))
        if cell.name:
            self._keep(cell.name, df, [f"connection:{handle.name}"])
        emit(table_of(df))

    def _keep(self, name: str, df: pl.DataFrame, sources: list[str]) -> None:
        self.results[name] = df
        self.sources[name] = list(dict.fromkeys(sources))

    # ================================================================== Python
    def _python(self, source: str, emit: Emit) -> None:
        if self.sandbox is None:
            self.sandbox = Sandbox(self.rt.settings, self.folder, self.params)
        try:
            r = self.sandbox.run(source, emit, self.results)
        except Stopped:
            raise KeyboardInterrupt from None
        except Died as e:
            self.close()
            self.results, self.frames, self.sources = {}, set(), {}
            raise CellError(str(e)) from None
        self.frames, self.params = set(r["frames"]), r["params"]
        self.python_memory = r["memory"] or self.python_memory
        self._track(source, r["changed"])
        if r["error"]:
            raise CellError(r["error"])

    def _track(self, source: str, changed: list[str]) -> None:
        """New frames come from every frame that the cell mentions."""
        try:
            used = {n.id for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Name)}
        except (SyntaxError, ValueError):
            return
        sources = list(dict.fromkeys(s for name in used for s in self.sources.get(name, [])))
        self.sources.update(dict.fromkeys(changed, sources))

    def interrupt(self) -> bool:
        """True when Python is busy and was told to stop; it then ends the cell itself."""
        return self.sandbox is not None and self.sandbox.interrupt()

    def close(self) -> None:
        if self.sandbox is not None:
            self.sandbox.close()
            self.sandbox = None


def main(path: str) -> int:
    """``python -m litebricks.notebooks.runner file.nb.py``: run the whole notebook, print results to the task log."""
    import os
    from pathlib import Path

    from ..runtime import Runtime
    from .format import parse

    cells = parse(Path(path).read_text(encoding="utf-8"))
    rt = Runtime.open(
        os.environ.get("LITEBRICKS_HOME"), query_timeout_seconds=24 * 3600
    )  # the task has its own time limit
    run_id = os.environ.get("LITEBRICKS_RUN_ID")
    runner = NotebookRunner(
        rt,
        os.environ.get("LITEBRICKS_PRINCIPAL", "admin"),
        "JOB" if run_id else "NOTEBOOK",
        run_id,
        os.environ.get("LITEBRICKS_FILE"),
        json.loads(os.environ.get("LITEBRICKS_PARAMS") or "{}"),
        str(Path(path).resolve().parent),
    )
    if run_id:
        task = os.environ["LITEBRICKS_TASK_KEY"]
        runner.on_check = lambda name, bad: rt.jobs.queue.note_check(run_id, task, name, bad)
    stdout = sys.stdout

    def emit(out: dict) -> None:
        stdout.write(
            _as_text(out) if out["type"] == "table" else out["text"] + ("\n" if out["type"] == "message" else "")
        )
        stdout.flush()

    for no, cell in enumerate(cells, 1):
        if cell.kind == "markdown" or not cell.source.strip():
            continue
        print(f"\n--- cell {no} | {engine_of(cell, rt)}" + (f" | {cell.name}" if cell.name else ""), flush=True)
        try:
            runner.run(cell, emit, str(no))
        except CellError as e:
            print(f"\nCell {no} failed:\n{e}", flush=True)
            runner.close()
            return 1
        finally:
            if run_id:
                rt.jobs.queue.note_memory(run_id, task, peak(), runner.python_memory)
    runner.close()
    rt.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
