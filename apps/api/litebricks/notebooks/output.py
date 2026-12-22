"""What a cell shows: printed text and tables, as messages for the page or as text for a task log."""

from __future__ import annotations

from collections.abc import Callable

Emit = Callable[[dict], None]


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
    def isatty(self) -> bool:
        return False


def _as_text(out: dict) -> str:
    if out["type"] != "table":
        return out["text"] if out["text"].endswith("\n") else out["text"] + "\n"
    cols, rows = [c["name"] for c in out["columns"]], out["rows"][:20]
    cells = [cols, *[["" if v is None else str(v)[:60] for v in r] for r in rows]]
    width = [max(len(r[i]) for r in cells) for i in range(len(cols))]
    lines = ["  ".join(v.ljust(w) for v, w in zip(r, width, strict=True)).rstrip() for r in cells]
    extra = f"... {len(out['rows']) - 20} more row(s)\n" if len(out["rows"]) > 20 else ""
    return "\n".join([lines[0], "  ".join("-" * w for w in width), *lines[1:]]) + "\n" + extra
