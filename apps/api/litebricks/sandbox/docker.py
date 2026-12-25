"""One container for the Python cells of one notebook or task, started with the ``docker`` command.

The container gets no volume, no network name of another service, no key and no Linux capability. Its files are gone
when it ends. The worker that starts it needs the Docker socket; the container never sees it.
"""

from __future__ import annotations

import logging
import subprocess
import threading
import time
from collections.abc import Iterable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..config import Settings
    from ..runtime import Runtime

log = logging.getLogger("litebricks.sandbox")
TASK, WORKER = "litebricks.task", "litebricks.worker"
WORKDIR = "/work"
BRIDGE = "lb-sandbox"


def command(s: Settings, name: str, task: str, worker: str, module: str) -> list[str]:
    limits = ["--memory", s.sandbox_memory, "--memory-swap", s.sandbox_memory, "--cpus", str(s.sandbox_cpus)]
    # /data is a volume in the image (where the server keeps its files): an empty tmpfs hides it
    writable = [f"{WORKDIR}:size=1g,mode=1777", "/tmp:size=1g,mode=1777", "/data:size=64k,mode=0555"]
    env = {"HOME": "/tmp", "PYTHONDONTWRITEBYTECODE": "1", "POLARS_MAX_THREADS": str(s.duckdb_threads)}
    return [
        *["docker", "run", "--rm", "--interactive", "--init", "--pull", "never", "--name", name],
        *["--label", f"{TASK}={task}", "--label", f"{WORKER}={worker}"],
        *["--network", s.sandbox_network, "--cap-drop", "ALL", "--security-opt", "no-new-privileges"],
        *["--pids-limit", "512", *limits, "--read-only"],
        *[x for t in writable for x in ("--tmpfs", t)],
        *[x for k, v in env.items() for x in ("--env", f"{k}={v}")],
        *["--workdir", WORKDIR, "--entrypoint", "python", s.sandbox_image, "-u", "-m", module],
    ]


def _docker(*args: str, timeout: float = 30) -> str:
    """Never raises: a container that is already gone is what we want."""
    try:
        r = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("docker %s: %s", args[0], e)
        return ""
    # "already": another worker was faster with the same network or removal
    if r.returncode and "already" not in r.stderr:
        log.warning("docker %s: %s", args[0], r.stderr.strip())
    return r.stdout.strip()


def interrupt(name: str) -> None:
    _docker("kill", "--signal", "INT", name, timeout=5)


def remove(task: str) -> None:
    """Remove what is left of a task whose process was killed."""
    ids = _docker("ps", "--all", "--quiet", "--filter", f"label={TASK}={task}").split()
    if ids:
        _docker("rm", "--force", *ids)


def sweep(installation: str, alive: Iterable[str]) -> None:
    """Remove the containers of workers that died without cleaning up. Another LiteBricks may use the same Docker:
    we do not know its workers, so its containers are not ours to judge.
    """
    workers = {f"{installation}/{w}" for w in alive}
    out = _docker("ps", "--all", "--filter", f"label={WORKER}", "--format", f'{{{{.ID}}}} {{{{.Label "{WORKER}"}}}}')
    found = [(i, w) for i, _, w in (line.partition(" ") for line in out.splitlines())]
    dead = [i for i, w in found if w.startswith(f"{installation}/") and w not in workers]
    if dead:
        log.info("Removing %s container(s) of dead workers", len(dead))
        _docker("rm", "--force", *dead)


def ensure_network(name: str) -> None:
    """A network with only sandboxes in it, which cannot reach each other either. The bridge has a fixed name, so a
    firewall rule on the VM can name it (docs/operations/production.md).
    """
    if name == "none" or _docker("network", "ls", "--quiet", "--filter", f"name=^{name}$"):
        return
    options = {"enable_icc": "false", "name": BRIDGE}
    flags = [x for k, v in options.items() for x in ("--opt", f"com.docker.network.bridge.{k}={v}")]
    _docker("network", "create", *flags, name)


def prepare(rt: Runtime, every: float = 60) -> None:
    """Called by every process that has workers."""
    if rt.settings.sandbox != "docker":
        return
    ensure_network(rt.settings.sandbox_network)

    def loop() -> None:
        while True:
            time.sleep(every)
            try:
                sweep(rt.store.installation, [w["id"] for w in rt.jobs.queue.status([])["workers"]])
            except Exception:  # noqa: BLE001 - e.g. a locked database; next time
                log.exception("Could not look for old containers")

    threading.Thread(target=loop, name="lb-sweeper", daemon=True).start()
