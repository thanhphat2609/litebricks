"""The process of one open notebook: ``python -m litebricks.notebooks.kernel <session id> <folder>``.

Runs the session's cells in order and keeps their variables. An interrupt (SIGINT) stops the running cell only.
"""

from __future__ import annotations

import os
import signal
import sys
import threading
import time

from ..runtime import Runtime
from .runner import CellError, NotebookRunner

POLL_SECONDS = 0.1
FLUSH_SECONDS = 0.3
MAX_TEXT = 200_000


class _Outputs:
    """Collects a cell's output; a timer stores it while the cell is still running."""

    def __init__(self, service, sid: str, seq: int):
        self.service, self.sid, self.seq = service, sid, seq
        self.items: list[dict] = []
        self.size, self.changed = 0, False
        self.lock = threading.Lock()
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def __call__(self, out: dict) -> None:
        with self.lock:
            self.changed = True
            if out["type"] != "text":
                self.items.append(out)
                return
            if self.size > MAX_TEXT:
                return
            text = out["text"]
            self.size += len(text)
            if self.size > MAX_TEXT:
                text += "\n... output is too long; the rest is not shown\n"
            if self.items and self.items[-1]["type"] == "text":
                self.items[-1] = {"type": "text", "text": self.items[-1]["text"] + text}
            else:
                self.items.append({"type": "text", "text": text})

    def _loop(self) -> None:
        while not self.done.wait(FLUSH_SECONDS):
            with self.lock:
                items, changed, self.changed = list(self.items), self.changed, False
            if changed:
                self.service.progress(self.sid, self.seq, items)

    def finish(self, status: str) -> None:
        self.done.set()
        self.thread.join()
        self.service.progress(self.sid, self.seq, self.items, status)


def main(sid: str, folder: str) -> int:
    rt = Runtime.open(os.environ.get("LITEBRICKS_HOME"), query_timeout_seconds=24 * 3600)  # the user can press Stop
    runner = NotebookRunner(
        rt,
        os.environ["LITEBRICKS_PRINCIPAL"],
        entity_id=sid,
        path=rt.store.query_one("SELECT path FROM nb_sessions WHERE id=?", (sid,))["path"],
        folder=folder,
    )
    running = False

    def on_interrupt(*_) -> None:
        if running and not runner.interrupt():
            raise KeyboardInterrupt

    signal.signal(signal.SIGINT, on_interrupt)
    service = rt.notebooks
    while True:
        item = service.next_cell(sid)
        if item is None:
            time.sleep(POLL_SECONDS)
            continue
        seq, cell = item
        out = _Outputs(service, sid, seq)
        status = "SUCCESS"
        try:
            try:
                running = True
                runner.run(cell, out)
            finally:
                running = False
        except KeyboardInterrupt:
            status = "CANCELED"
            out({"type": "message", "text": "Stopped"})
        except CellError as e:
            status = "FAILED"
            out({"type": "error", "text": str(e)})
        except Exception as e:  # noqa: BLE001 - never lose the session because of one cell
            status = "FAILED"
            out({"type": "error", "text": f"Internal error: {type(e).__name__}: {e}"})
        out.finish(status)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
