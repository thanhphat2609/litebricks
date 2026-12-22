#!/usr/bin/env python3
"""How many queue workers fit on this machine? (non-prod capacity check, stdlib only)

  python infrastructure/scripts/worker_capacity.py                          # default slices
  python infrastructure/scripts/worker_capacity.py --etl 1:2 --heavy 4:8 --workers etl=3,heavy=1

Slices are CPUS:GIB per worker (the LB_*_CPUS / LB_*_MEM values in non-prod/.env). The machine's CPU/RAM come from
`docker info` (what Docker Desktop grants), falling back to the OS. Part of the machine is reserved for the OS, the
API/UI container and Docker itself.
"""

from __future__ import annotations

import argparse
import math
import os
import sys

from gen_queues import GIB, _docker_resources, _os_memory  # same directory


def parse_slice(text: str) -> tuple[float, float]:
    cpus, _, gib = text.partition(":")
    try:
        c, g = float(cpus), float(gib)
    except ValueError:
        raise SystemExit(f"bad slice {text!r}: use CPUS:GIB, e.g. 2:3") from None
    if c <= 0 or g <= 0:
        raise SystemExit("slice values must be > 0")
    return c, g


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--etl", default="2:3", help="CPUS:GIB per etl worker (default 2:3)")
    ap.add_argument("--heavy", default="2:4", help="CPUS:GIB per heavy worker (default 2:4)")
    ap.add_argument("--interactive", default="2:4", help="CPUS:GIB for open notebooks (default 2:4)")
    ap.add_argument("--notebooks", type=int, default=4, help="open notebooks at once (LB_NOTEBOOKS)")
    ap.add_argument("--etl-concurrency", type=int, default=2, help="tasks per etl worker (LB_ETL_CONCURRENCY)")
    ap.add_argument("--heavy-concurrency", type=int, default=1, help="tasks per heavy worker (LB_HEAVY_CONCURRENCY)")
    ap.add_argument("--workers", help="check a plan, e.g. etl=3,heavy=1,interactive=1")
    ap.add_argument("--reserve", type=float, default=0.25, help="fraction kept for OS + API/UI (default 0.25)")
    ap.add_argument("--mem-gb", type=float, help="override detected memory (GiB)")
    ap.add_argument("--cpus", type=float, help="override detected CPU count")
    a = ap.parse_args()

    det = None if (a.mem_gb and a.cpus) else _docker_resources()
    mem = int(a.mem_gb * GIB) if a.mem_gb else (det[0] if det else _os_memory())
    cpus = a.cpus or (det[1] if det else os.cpu_count() or 1)
    src = "overrides" if a.mem_gb and a.cpus else ("docker info" if det else "operating system")
    usable_c, usable_g = cpus * (1 - a.reserve), mem / GIB * (1 - a.reserve)
    slices = {"etl": parse_slice(a.etl), "heavy": parse_slice(a.heavy), "interactive": parse_slice(a.interactive)}

    print(
        f"Machine ({src}): {cpus} CPU, {mem / GIB:.1f} GiB RAM; usable for workers after {a.reserve:.0%} reserve: "
        f"{usable_c:.1f} CPU, {usable_g:.1f} GiB\n"
    )
    print(f"{'queue':<13}{'slice per worker':>20}{'max workers alone':>20}")
    for name, (c, g) in slices.items():
        n = min(math.floor(usable_c / c), math.floor(usable_g / g))
        print(f"{name:<13}{f'{c:g} CPU / {g:g} GiB':>20}{n:>20}")

    if a.workers:
        plan = {}
        for part in a.workers.split(","):
            k, _, v = part.partition("=")
            if k not in slices or not v.isdigit():
                raise SystemExit(f"bad --workers entry {part!r}: use etl=N,heavy=N,interactive=N")
            plan[k] = int(v)
        need_c = sum(slices[k][0] * n for k, n in plan.items())
        need_g = sum(slices[k][1] * n for k, n in plan.items())
        ok = need_c <= usable_c and need_g <= usable_g
        print(f"\nPlan {plan}: needs {need_c:g} CPU / {need_g:g} GiB -> {'FITS' if ok else 'DOES NOT FIT'}")
        if not ok:
            print(
                "Lower the worker counts or the slices (LB_*_CPUS / LB_*_MEM), or give Docker Desktop more resources."
            )
        conc = {"etl": a.etl_concurrency, "heavy": a.heavy_concurrency, "interactive": a.notebooks}
        total = {k: n * conc[k] for k, n in plan.items()}
        print(
            "Tasks that can run in parallel: "
            + ", ".join(f"{k} {n}x{conc[k]}={total[k]}" for k, n in plan.items())
            + f"  (total {sum(total.values())})"
        )
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
