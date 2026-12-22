"""The other end of the pipe: ``python -m litebricks.sandbox.child``. Keeps the variables and runs Python cells.

It has no access to LiteBricks: no metastore, no storage key, no library. It only gets the frames of earlier cells and
answers with frames and output. When the pipe closes, it ends.
"""

from __future__ import annotations

import ast
import linecache
import os
import queue
import signal
import sys
import threading
import traceback
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

import polars as pl
import pyarrow as pa

from ..jobs.memory import peak
from ..values import json_safe
from .wire import Closed, receive, receive_frame, send, send_frame

SHOWN_ROWS = 1000
FRAMES = (pl.DataFrame, pl.LazyFrame, pa.Table)


class _Out:
    """Stands in for stdout and stderr while a cell runs."""

    encoding = "utf-8"

    def __init__(self, emit):
        self.emit = emit

    def write(self, text: str) -> int:
        if text:
            self.emit({"type": "text", "text": text})
        return len(text)

    def flush(self) -> None: ...
    def isatty(self) -> bool:
        return False


def table_of(value: Any) -> dict | None:
    """A frame as the message for the page; None when it is something else."""
    more = False
    if isinstance(value, pl.LazyFrame):
        value = value.head(SHOWN_ROWS + 1).collect()
    elif isinstance(value, pa.Table):
        value = pl.from_arrow(value.slice(0, SHOWN_ROWS + 1))
    elif isinstance(value, pl.Series):
        value = value.to_frame(value.name or "value")
    if not isinstance(value, pl.DataFrame):
        return None
    more = value.height > SHOWN_ROWS
    head = value.head(SHOWN_ROWS)
    return {
        "type": "table",
        "columns": [{"name": n, "type": str(t)} for n, t in head.schema.items()],
        "rows": [[json_safe(v.to_list() if isinstance(v, pl.Series) else v) for v in r] for r in head.rows()],
        "truncated": more,
    }


class Child:
    def __init__(self, source, target):
        self.source, self.target = source, target
        self.lock = threading.Lock()
        self.inbox: queue.Queue = queue.Queue()
        self.running = False
        self.count = 0
        self.vars: dict[str, Any] = {"__name__": "__main__", "__builtins__": __builtins__, "display": self.display}

    # ================================================================== messages
    def send(self, message: dict) -> None:
        with self.lock:
            send(self.target, message)

    def emit(self, out: dict) -> None:
        self.send({"out": out})

    def show(self, value: Any) -> None:
        text = value if isinstance(value, str) else None
        self.emit(table_of(value) or {"type": "text", "text": f"{repr(value) if text is None else text}\n"})

    def display(self, *values: Any) -> None:
        for v in values:
            self.show(v)

    def listen(self) -> None:
        """Reads all the time, so the process also ends when the other side dies while a cell runs."""
        try:
            while True:
                m = receive(self.source)
                self.inbox.put((m, receive_frame(self.source) if m.get("data") else None))
        except (Closed, ValueError):
            os._exit(0)

    def loop(self) -> None:
        self.send({"ready": True})
        while True:
            m, data = self.inbox.get()
            getattr(self, f"do_{m['do']}")(m, data)

    # ================================================================== what the other side can ask for
    def do_start(self, m: dict, files: pl.DataFrame | None) -> None:
        for path, content in files.iter_rows() if files is not None else ():
            target = Path(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        self.vars["params"] = m["params"]
        sys.path[0] = os.getcwd()  # import helpers next to the notebook

    def do_put(self, m: dict, data: pl.DataFrame) -> None:
        self.vars[m["name"]] = data.lazy()

    def do_get(self, m: dict, _: None) -> None:
        try:
            self.running = True
            v = self.vars.get(m["name"])
            v = v.collect() if isinstance(v, pl.LazyFrame) else v
            table = v if isinstance(v, pa.Table) else v.to_arrow()
        except KeyboardInterrupt:
            self.running = False
            self.send({"stopped": True})
            return
        except BaseException as e:  # noqa: BLE001 - a lazy frame runs the user's code
            self.running = False
            self.send({"error": f"{type(e).__name__}: {e}"})
            return
        self.running = False
        with self.lock:
            send(self.target, {"data": True})
            send_frame(self.target, table)

    def do_run(self, m: dict, _: None) -> None:
        self.count += 1
        before = dict(self.vars)
        result: dict[str, Any] = {}
        try:
            try:
                self.running = True
                error = self.execute(m["source"], f"<cell {self.count}>")
            finally:
                self.running = False
            if error:
                result["error"] = error
        except KeyboardInterrupt:
            result["stopped"] = True
        frames = [k for k, v in self.vars.items() if isinstance(v, FRAMES)]
        params = self.vars.get("params")
        self.send(
            {
                "done": True,
                **result,
                "frames": frames,
                "changed": [k for k in frames if before.get(k) is not self.vars[k]],
                "memory": peak(),
                "params": {str(k): v for k, v in params.items()} if isinstance(params, dict) else {},
            }
        )

    # ================================================================== the user's code
    def execute(self, source: str, filename: str) -> str | None:
        """Run a cell and show its last expression. Returns the error, ready to show."""
        linecache.cache[filename] = (len(source), None, [x + "\n" for x in source.split("\n")], filename)
        out = _Out(self.emit)
        try:
            tree = ast.parse(source, filename)
            last = tree.body.pop() if tree.body and isinstance(tree.body[-1], ast.Expr) else None
            with redirect_stdout(out), redirect_stderr(out):
                exec(compile(tree, filename, "exec"), self.vars)
                if last is not None:
                    value = eval(compile(ast.Expression(last.value), filename, "eval"), self.vars)
                    if value is not None:
                        self.show(value)
        except SystemExit as e:
            return f"The cell called exit({e.code!r})" if e.code not in (None, 0) else None
        except KeyboardInterrupt:
            raise
        except BaseException as e:  # noqa: BLE001 - user code may raise anything
            return self.trace(e)
        return None

    @staticmethod
    def trace(e: BaseException) -> str:
        """The traceback from the user's cell on, without the frames of LiteBricks."""
        if isinstance(e, SyntaxError):
            return "".join(traceback.format_exception_only(e)).strip()
        tb = e.__traceback__
        while tb is not None and not tb.tb_frame.f_code.co_filename.startswith("<cell"):
            tb = tb.tb_next
        return "".join(traceback.format_exception(type(e), e, tb)).strip()


def main() -> None:
    source = os.fdopen(os.dup(0), "rb", 1024 * 1024)
    target = os.fdopen(os.dup(1), "wb", 1024 * 1024)
    null = os.open(os.devnull, os.O_RDWR)  # the user's code (and programs it starts) must not write into the pipe
    os.dup2(null, 0)
    os.dup2(2, 1)
    child = Child(source, target)

    def interrupt(*_) -> None:
        if child.running:
            raise KeyboardInterrupt

    signal.signal(signal.SIGINT, interrupt)
    threading.Thread(target=child.listen, daemon=True).start()
    child.loop()


if __name__ == "__main__":
    main()
