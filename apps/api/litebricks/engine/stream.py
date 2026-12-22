"""The result of a query as a stream, so writing a table never needs the whole result in memory."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator

import pyarrow as pa
from deltalake import write_deltalake

from ..errors import BadRequest
from .arrow import _normalize_schema

BATCH_ROWS = 100_000


class Stream:
    """Batches on their way from DuckDB to delta-rs, in types that Delta knows. Can be read once.

    ``cancel`` stops the query that makes the batches.
    """

    def __init__(self, source: pa.RecordBatchReader, cancel: Callable[[], None] = lambda: None):
        self.source, self.cancel = source, cancel
        self.schema = _normalize_schema(source.schema)
        self.change: Callable[[pa.RecordBatch], pa.RecordBatch] = lambda b: b.cast(self.schema, safe=False)
        self.rows = 0
        self.error: Exception | None = None  # ours; delta-rs would only pass on its text

    def aligned(self, target: pa.Schema, names: list[str]) -> Stream:
        """The columns in the order and types of a table; a column that is not in ``names`` becomes NULL."""

        def change(b: pa.RecordBatch) -> pa.RecordBatch:
            given = dict(zip(names, b.columns, strict=True))
            columns = [given[f.name].cast(f.type) if f.name in given else pa.nulls(b.num_rows, f.type) for f in target]
            return pa.RecordBatch.from_arrays(columns, schema=target)

        self.schema, self.change = target, change
        return self

    def _batches(self) -> Iterator[pa.RecordBatch]:
        try:
            for b in self.source:
                self.rows += b.num_rows
                yield self.change(b)
        except OSError as e:  # DuckDB failed or was interrupted while it made the next batch
            text = str(e)
            late = "interrupted" in text.lower()
            self.error = BadRequest("Query cancelled: exceeded the time limit" if late else f"SQL error: {text}")
            raise self.error from None
        except Exception as e:
            self.error = e
            raise

    def write(self, target: str, **options) -> None:
        """Write to a Delta table. In a thread, because Python cannot be interrupted inside delta-rs."""
        failed: list[Exception] = []

        def work() -> None:
            try:
                write_deltalake(target, pa.RecordBatchReader.from_batches(self.schema, self._batches()), **options)
            except Exception as e:  # noqa: BLE001
                failed.append(self.error or e)

        t = threading.Thread(target=work, name="lb-write", daemon=True)
        t.start()
        try:
            while t.is_alive():
                t.join(0.2)
        except KeyboardInterrupt:  # the user pressed Stop
            self.cancel()
            t.join()
            raise
        if failed:
            raise failed[0]
