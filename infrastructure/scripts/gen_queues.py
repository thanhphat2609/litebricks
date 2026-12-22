#!/usr/bin/env python3
"""Generate a compose file with one worker service per queue, sized from this machine's resources.

  python infrastructure/scripts/gen_queues.py --queues etl:2,heavy:1            # non-prod, one machine
  python infrastructure/scripts/gen_queues.py --count 3                             # queues q1..q3, equal share
  python infrastructure/scripts/gen_queues.py --target worker-vm --queues heavy     # run ON a prod worker VM

Queue spec is NAME[:WEIGHT]; a queue with weight 2 gets twice the CPU/RAM/disk of a weight-1 queue.
The machine's CPU/RAM come from `docker info` (what Docker Desktop actually grants), falling back to the OS.
Stdlib only. The generated file is machine-specific and git-ignored.

The queue `interactive` (open notebooks) can be sized here too: --queues etl:2,heavy:1,interactive:1
Custom queue names must also be in LITEBRICKS_QUEUES (in .env), which the server and all workers read.
"""

from __future__ import annotations

import argparse
import ctypes
import math
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

MIB = 1024**2
GIB = 1024**3
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
MIN_QUEUE_MEM_MIB = 1024
HERE = Path(__file__).resolve().parent
DEFAULT_OUT = {
    "nonprod": HERE.parent / "non-prod" / "docker-compose.queues.generated.yml",
    "worker-vm": HERE.parent / "prod" / "multi-vm" / "worker" / "docker-compose.workers.generated.yml",
}


def _docker_resources() -> tuple[int, int, str] | None:
    try:
        out = subprocess.run(
            ["docker", "info", "--format", "{{.MemTotal}} {{.NCPU}}"],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        ).stdout.split()
        return int(out[0]), int(out[1]), "docker info"
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def _os_memory() -> int:
    system = platform.system()
    if system == "Linux":
        with open("/proc/meminfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) * 1024
    if system == "Darwin":
        return int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, check=True).stdout)
    if system == "Windows":

        class MemStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        st = MemStatus()
        st.dwLength = ctypes.sizeof(MemStatus)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
        return int(st.ullTotalPhys)
    raise RuntimeError(f"cannot detect memory on {system}; pass --mem-gb")


def parse_queues(spec: str | None, count: int | None) -> list[tuple[str, float]]:
    if (spec is None) == (count is None):
        raise SystemExit("give exactly one of --queues NAME[:WEIGHT],... or --count N")
    if count is not None:
        if count < 1:
            raise SystemExit("--count must be >= 1")
        return [(f"q{i}", 1.0) for i in range(1, count + 1)]
    queues = []
    for part in spec.split(","):
        name, _, weight = part.strip().partition(":")
        if not NAME_RE.match(name):
            raise SystemExit(
                f"invalid queue name {name!r}: lowercase letters, digits, '-' (max 31, start with a letter)"
            )
        w = float(weight) if weight else 1.0
        if w <= 0:
            raise SystemExit(f"weight for {name!r} must be > 0")
        queues.append((name, w))
    if len({n for n, _ in queues}) != len(queues):
        raise SystemExit("duplicate queue name")
    return queues


def size_queues(queues, cpus: float, mem_mib: int, disk_mib: int):
    total_w = sum(w for _, w in queues)
    rows = []
    for name, w in queues:
        share = w / total_w
        q_cpus = max(0.5, math.floor(cpus * share * 4) / 4)  # quarter-CPU granularity
        q_mem = int(mem_mib * share)
        if q_mem < MIN_QUEUE_MEM_MIB:
            raise SystemExit(
                f"queue {name!r} would get only {q_mem} MiB (< {MIN_QUEUE_MEM_MIB}); "
                "use fewer queues, a smaller --reserve, or a bigger machine"
            )
        concurrency = max(1, min(math.floor(q_cpus), q_mem // 1024))  # >= ~1 GiB per concurrent task
        rows.append(
            {
                "name": name,
                "cpus": q_cpus,
                "mem_mib": q_mem,
                "disk_mib": int(disk_mib * share),
                "concurrency": concurrency,
                "duckdb_mem_mib": int(q_mem * 0.6 / concurrency),  # a task can use half as much again as its limit
                "duckdb_threads": max(1, math.floor(q_cpus / concurrency)),
            }
        )
    return rows


def render(rows, target: str, master_host: str) -> str:
    names = [r["name"] for r in rows if r["name"] != "interactive"]
    out = [
        "# GENERATED by infrastructure/scripts/gen_queues.py - do not edit, do not commit (machine-specific).",
        f"# target: {target}. Set LITEBRICKS_QUEUES={','.join(names)} in .env.",
        "services:",
    ]
    for r in rows:
        n = r["name"]
        out += [
            f"  worker-{n}:",
            "    image: ${LB_IMAGE:-litebricks:local}",
            f'    command: ["worker", "--queue", "{n}", "--concurrency", "{r["concurrency"]}"]',
            "    restart: unless-stopped",
            "    init: true",
            f"    cpus: {r['cpus']}",
            f"    mem_limit: {r['mem_mib']}m",
            f"    memswap_limit: {r['mem_mib']}m          # no swap: a runaway job is OOM-killed, not the host",
            "    environment:",
            "      LITEBRICKS_QUEUES: ${LITEBRICKS_QUEUES:-etl,heavy}",
            f"      LITEBRICKS_DUCKDB_MEMORY_LIMIT: {r['duckdb_mem_mib']}MB",
            f"      LITEBRICKS_DUCKDB_THREADS: {r['duckdb_threads']}",
            f"      LITEBRICKS_DISK_BUDGET_MB: {r['disk_mib']}   # advisory: Docker cannot hard-limit disk",
        ]
        if target == "nonprod":
            out += [
                "      LITEBRICKS_HOME: /data",
                "      LITEBRICKS_STORAGE_URI: ${LITEBRICKS_STORAGE_URI:?set in .env}",
                "      AZURE_STORAGE_CONNECTION_STRING: ${AZURE_STORAGE_CONNECTION_STRING:?set in .env}",
                "      LITEBRICKS_SANDBOX: ${LITEBRICKS_SANDBOX:-docker}",
                "      LITEBRICKS_SANDBOX_MEMORY: ${LB_PYTHON_MEM:-2g}",
                "      LITEBRICKS_SANDBOX_CPUS: ${LB_PYTHON_CPUS:-2}",
                "    stop_grace_period: 20s",
                "    healthcheck: {disable: true}",
                "    volumes:",
                "      - lb_data:/data",
                "      - /var/run/docker.sock:/var/run/docker.sock",
                '    group_add: ["${DOCKER_GID:-0}"]',
                "    depends_on:",
                "      litebricks:",
                "        condition: service_healthy",
            ]
        else:
            out += [
                "      LITEBRICKS_HOME: /scratch",
                "      LITEBRICKS_METASTORE_URL: ${LITEBRICKS_METASTORE_URL:?set in .env}",
                "      LITEBRICKS_STORAGE_URI: ${LITEBRICKS_STORAGE_URI:?set in .env}",
                *[
                    f"      {k}: ${{{k}:-}}"
                    for k in (
                        "AZURE_STORAGE_ACCOUNT_NAME",
                        "AZURE_STORAGE_ACCOUNT_KEY",
                        "AZURE_STORAGE_SAS_TOKEN",
                        "AZURE_STORAGE_CONNECTION_STRING",
                        "AZURE_CLIENT_ID",
                    )
                ],
                "      LITEBRICKS_SECRET_KEY_FILE: /run/secrets/lb_secret_key",
                f"      LITEBRICKS_MASTER: {master_host}",
                "    volumes:",
                f"      - scratch-{n}:/scratch",
                "    secrets:",
                "      - lb_secret_key",
                "    security_opt:",
                "      - no-new-privileges:true",
                "    cap_drop: [ALL]",
            ]
        out.append("")
    if target == "worker-vm":
        out += [
            "secrets:",
            "  lb_secret_key:",
            "    file: ${LB_SECRET_KEY_PATH:?path to a copy of the master's secret.key}",
            "",
        ]
    out += ["volumes:"] if target == "worker-vm" else []
    if target == "worker-vm":
        out += [f"  scratch-{r['name']}:" for r in rows]
    return "\n".join(out).rstrip() + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--queues", help="NAME[:WEIGHT],... e.g. etl:2,heavy:1")
    ap.add_argument("--count", type=int, help="number of equal queues named q1..qN")
    ap.add_argument("--target", choices=["nonprod", "worker-vm"], default="nonprod")
    ap.add_argument(
        "--reserve",
        type=float,
        help="fraction of CPU/RAM kept for the OS and, for nonprod, the API/UI container "
        "(default 0.25 nonprod, 0.10 worker-vm)",
    )
    ap.add_argument("--disk-fraction", type=float, default=0.5, help="fraction of free disk budgeted to queues")
    ap.add_argument("--disk-path", default=".", help="path whose filesystem is measured for free disk")
    ap.add_argument("--mem-gb", type=float, help="override detected memory (GiB)")
    ap.add_argument("--cpus", type=float, help="override detected CPU count")
    ap.add_argument("--master-host", default="${LB_MASTER_HOST:-master.internal}", help="worker-vm: master VM address")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--dry-run", action="store_true", help="print the plan, write nothing")
    a = ap.parse_args()

    queues = parse_queues(a.queues, a.count)
    reserve = a.reserve if a.reserve is not None else (0.25 if a.target == "nonprod" else 0.10)
    if not 0 <= reserve < 1:
        raise SystemExit("--reserve must be in [0, 1)")

    det = _docker_resources() if a.target == "nonprod" and not (a.mem_gb and a.cpus) else None
    if a.mem_gb:
        mem_total, src = int(a.mem_gb * GIB), "--mem-gb"
    elif det:
        mem_total, src = det[0], det[2]
    else:
        mem_total, src = _os_memory(), "operating system"
    cpus_total = a.cpus or (det[1] if det else os.cpu_count() or 1)
    free_disk = shutil.disk_usage(a.disk_path).free

    usable_mem = int(mem_total * (1 - reserve)) // MIB
    usable_cpu = cpus_total * (1 - reserve)
    disk_mib = int(free_disk * a.disk_fraction) // MIB
    rows = size_queues(queues, usable_cpu, usable_mem, disk_mib)

    print(f"Machine ({src}): {cpus_total} CPU, {mem_total / GIB:.1f} GiB RAM, {free_disk / GIB:.0f} GiB free disk")
    print(
        f"Reserved {reserve:.0%} for OS{' + API/UI' if a.target == 'nonprod' else ''}; "
        f"{a.disk_fraction:.0%} of free disk budgeted\n"
    )
    print(f"{'queue':<14}{'cpus':>6}{'RAM':>10}{'disk budget':>13}{'concurrency':>13}{'duckdb mem/task':>17}")
    for r in rows:
        print(
            f"{r['name']:<14}{r['cpus']:>6}{r['mem_mib'] / 1024:>8.1f}G{r['disk_mib'] / 1024:>11.0f}G"
            f"{r['concurrency']:>13}{r['duckdb_mem_mib']:>15}MB"
        )
    print("\nCPU/RAM are hard limits (container cgroups). Disk is a budget only: Docker cannot limit it per container.")
    if a.dry_run:
        return 0
    out = a.out or DEFAULT_OUT[a.target]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(rows, a.target, a.master_host), encoding="utf-8")
    print(f"\nwrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
