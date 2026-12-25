"""Starting and stopping the OS processes that run user code (job tasks and open notebooks)."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import uuid
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..runtime import Runtime


def worker_id(host: str, name: str | None = None, suffix: str = "") -> tuple[str, str]:
    """(name of the machine, unique id of this worker)."""
    return host, (name or os.environ.get("LITEBRICKS_WORKER_ID") or f"{host}-{uuid.uuid4().hex[:6]}") + suffix


def task_env(rt: Runtime, user: str, task: str, worker: str) -> dict[str, str]:
    """Environment of a process that works as ``user``, with the memory and thread limits of this worker."""
    s = rt.settings
    env = {
        **os.environ,
        "LITEBRICKS_HOME": str(s.home),
        "LITEBRICKS_PRINCIPAL": user,
        "LITEBRICKS_DUCKDB_MEMORY_LIMIT": s.duckdb_memory_limit,
        "LITEBRICKS_DUCKDB_THREADS": str(s.duckdb_threads),
        "POLARS_MAX_THREADS": os.environ.get("POLARS_MAX_THREADS") or str(s.duckdb_threads),
        "LITEBRICKS_SANDBOX": s.sandbox,
        "LITEBRICKS_SANDBOX_TASK": task,
        "LITEBRICKS_SANDBOX_WORKER": f"{rt.store.installation}/{worker}",
        "PYTHONUNBUFFERED": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    if s.storage_uri:  # it must read and write the same storage as the server
        env["LITEBRICKS_STORAGE_URI"] = s.storage_uri
    return env


def popen(cmd: list[str], **kwargs: Any) -> subprocess.Popen:
    """Start a task process in its own group. On Linux it dies with its worker, and it is the first to go when memory
    runs out.
    """
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
        if shutil.which("setpriv"):  # util-linux: without this, a killed worker leaves its task running unseen
            cmd = ["setpriv", "--pdeathsig", "KILL", "--", *cmd]
    proc = subprocess.Popen(cmd, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kwargs)
    with suppress(OSError):  # not Linux, or already finished
        Path(f"/proc/{proc.pid}/oom_score_adj").write_text("900")
    return proc


def kill_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, check=False)
            else:
                os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
    proc.wait()
