"""Stops a running statement when its user asks for it."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress

import duckdb

from ...errors import BadRequest


class Stopped(BadRequest):
    def __init__(self) -> None:
        super().__init__("Query stopped")


class _Running:
    def __init__(self) -> None:
        self.stopped = False
        self.done = threading.Event()
        self.cons: list[duckdb.DuckDBPyConnection] = []


class Stops:
    """The statements that run in this process. A statement runs in one thread, from start to end."""

    def __init__(self) -> None:
        self._running: dict[tuple[str, str], _Running] = {}
        self._here = threading.local()

    @contextmanager
    def watch(self, user: str, query_id: str | None) -> Iterator[None]:
        """Inside, ``stop`` works for this statement. Without an id nobody can ask for it."""
        if not query_id:
            yield
            return
        key, run = (user, query_id), _Running()
        self._running[key] = self._here.run = run
        try:
            yield
            # a write that was finished when the user pressed Stop is not undone, so its result is shown
        except Exception as e:
            if run.stopped:
                raise Stopped() from e
            raise
        finally:
            run.done.set()
            self._here.run = None
            if self._running.get(key) is run:
                del self._running[key]

    def check(self) -> None:
        """Between two steps: do not start the next one after a stop."""
        run = getattr(self._here, "run", None)
        if run and run.stopped:
            raise Stopped()

    def add(self, con: duckdb.DuckDBPyConnection) -> None:
        run = getattr(self._here, "run", None)
        if run:
            run.cons.append(con)
            self.check()

    def stop(self, user: str, query_id: str, wait: float = 5) -> bool:
        """Only the user's own statement. True when it has ended."""
        run = self._running.get((user, query_id))
        if run is None:
            return True
        run.stopped = True
        end = time.monotonic() + wait
        # again and again: an interrupt between two queries of one statement does nothing
        while not run.done.wait(0.05) and time.monotonic() < end:
            for con in list(run.cons):
                with suppress(duckdb.Error):  # already closed
                    con.interrupt()
        return run.done.is_set()
