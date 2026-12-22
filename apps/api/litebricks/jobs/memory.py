"""How much memory a process used and what the machine has, read from ``/proc``. None where that does not exist."""

from __future__ import annotations

import os
import re
from pathlib import Path

MIB = 1024 * 1024


def _read(path: str, key: str) -> int | None:
    try:
        m = re.search(rf"^{key}:\s+(\d+) kB", Path(path).read_text(), re.MULTILINE)
    except OSError:  # not Linux, or the process has ended
        return None
    return int(m[1]) * 1024 if m else None


def peak(pid: int | str = "self") -> int | None:
    """The most memory (bytes) this process had at one time."""
    return _read(f"/proc/{pid}/status", "VmHWM")


def machine() -> dict:
    return {
        "cpus": os.cpu_count(),
        "memory_total": _read("/proc/meminfo", "MemTotal"),
        "memory_available": _read("/proc/meminfo", "MemAvailable"),
    }
