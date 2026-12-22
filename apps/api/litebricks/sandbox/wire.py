"""How the two sides talk over a pipe: JSON messages, and data frames as Arrow streams. Never pickle."""

from __future__ import annotations

import io
import json
import struct
from typing import Any, BinaryIO

import polars as pl
import pyarrow as pa

MAX_MESSAGE = 64 * 1024 * 1024
MAX_CHUNK = 16 * 1024 * 1024
BATCH_ROWS = 256 * 1024


class Closed(Exception):
    """The other side is gone."""


def _read(f: BinaryIO, n: int) -> bytes:
    parts = []
    while n:
        data = f.read(n)
        if not data:
            raise Closed
        parts.append(data)
        n -= len(data)
    return b"".join(parts)


def _length(f: BinaryIO, limit: int) -> int:
    (n,) = struct.unpack(">I", _read(f, 4))
    if n > limit:
        raise Closed  # not a message of ours: do not try to follow it
    return n


def send(f: BinaryIO, message: dict) -> None:
    data = json.dumps(message, default=str).encode()
    if len(data) > MAX_MESSAGE:
        raise ValueError("The output of this cell is too large to show")
    f.write(struct.pack(">I", len(data)) + data)
    f.flush()


def receive(f: BinaryIO) -> dict:
    try:
        message = json.loads(_read(f, _length(f, MAX_MESSAGE)))
    except ValueError:
        raise Closed from None
    if not isinstance(message, dict):
        raise Closed
    return message


class _Writer(io.RawIOBase):
    """Cuts what is written into chunks with a length, so the reader knows where the data ends."""

    def __init__(self, f: BinaryIO):
        self.f = f

    def writable(self) -> bool:
        return True

    def write(self, data: Any) -> int:
        view = memoryview(data).cast("B")
        for i in range(0, len(view), MAX_CHUNK):
            part = view[i : i + MAX_CHUNK]
            self.f.write(struct.pack(">I", len(part)))
            self.f.write(part)
        return len(view)


class _Reader(io.RawIOBase):
    def __init__(self, f: BinaryIO):
        self.f, self.left, self.done = f, 0, False

    def readable(self) -> bool:
        return True

    def readinto(self, target: Any) -> int:
        if not self.left and not self.done:
            self.left = _length(self.f, MAX_CHUNK)
            self.done = self.left == 0
        if self.done:
            return 0
        data = _read(self.f, min(self.left, len(target)))
        target[: len(data)] = data
        self.left -= len(data)
        return len(data)


def send_frame(f: BinaryIO, table: pa.Table) -> None:
    """The caller has made sure that ``table`` is ready, so only the pipe itself can fail here."""
    out = _Writer(f)
    try:
        with pa.ipc.new_stream(pa.PythonFile(out, mode="w"), table.schema) as stream:
            stream.write_table(table, max_chunksize=BATCH_ROWS)
    finally:
        f.write(struct.pack(">I", 0))
        f.flush()


def receive_frame(f: BinaryIO) -> pl.DataFrame:
    raw = _Reader(f)
    try:
        table = pa.ipc.open_stream(pa.PythonFile(io.BufferedReader(raw, 1024 * 1024), mode="r")).read_all()
        table.validate(full=True)  # it may come from code that we do not trust
        return pl.from_arrow(table)
    except (pa.ArrowException, OSError) as e:
        raise ValueError(f"The data could not be read: {e}") from None
    finally:
        skip = bytearray(1024 * 1024)
        while raw.readinto(skip):  # the next message starts after the data
            pass


def files_to_bytes(files: dict[str, bytes]) -> pa.Table:
    return pa.table({"path": list(files), "data": pa.array(files.values(), pa.binary())})
