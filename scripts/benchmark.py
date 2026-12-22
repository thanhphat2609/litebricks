"""How fast is LiteBricks on this machine, and how much memory does it need? Results: docs/operations/benchmark.md

  python scripts/benchmark.py 1 10            # sizes in GB; needs about a third of that as free disk space, and as
                                              # much again for the large GROUP BY
  python scripts/benchmark.py 100 --memory 8GB --home /mnt/big/bench

A size is the size of the rows as CSV text (as in TPC-H). Every step runs in a process of its own, like a job task,
with the memory limit of one task; its memory is the most that process used. The data folder is removed at the end.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROWS = """SELECT i AS order_id, DATE '2024-01-01' + CAST(i * 730 // {rows} AS INTEGER) AS day,
  CAST(hash(i) % {customers} AS INTEGER) AS customer_id, CAST(hash(i * 7) % 2000 AS INTEGER) AS product_id,
  CAST(1 + hash(i * 3) % 9 AS INTEGER) AS quantity,
  CAST((100 + hash(i * 11) % 99900) / 100.0 AS DECIMAL(10,2)) AS price,
  ['new', 'paid', 'sent', 'returned'][1 + CAST(hash(i * 13) % 4 AS INTEGER)] AS status,
  ['web', 'shop', 'phone'][1 + CAST(hash(i * 17) % 3 AS INTEGER)] || ' order, ' || ['leave at the door',
    'call before delivery', 'gift, no invoice in the box', 'no comment'][1 + CAST(hash(i * 19) % 4 AS INTEGER)] AS note
  FROM range({start}, {stop}) t(i)"""
WEEK = "day >= DATE '2025-06-02' AND day < DATE '2025-06-09'"
SQL = {
    "Whole table: GROUP BY status": "SELECT status, count(*), sum(quantity * price) FROM sales GROUP BY status",
    "One week of two years": f"SELECT count(*), sum(price) FROM sales WHERE {WEEK}",
    "JOIN with customers, top 20": "SELECT c.city, s.status, sum(s.price) t FROM sales s JOIN customers c"
    " USING (customer_id) GROUP BY ALL ORDER BY t DESC LIMIT 20",
    "GROUP BY customer (large result)": "SELECT customer_id, count(*) n, sum(price) t, max(day) d FROM sales"
    " GROUP BY customer_id ORDER BY t DESC LIMIT 20",
    "Write a table: day x product": "CREATE OR REPLACE TABLE daily AS SELECT day, product_id, sum(quantity) q,"
    " sum(quantity * price) t FROM sales GROUP BY day, product_id",
    "MERGE 100,000 changed rows": "MERGE INTO sales t USING (SELECT order_id, 'sent' AS status FROM sales"
    f" WHERE {WEEK} LIMIT 100000) s ON t.order_id = s.order_id WHEN MATCHED THEN UPDATE SET status = s.status",
}
LOAD, POLARS = (
    "Load (makes the rows, writes Delta)",
    "One week to Polars, GROUP BY there",
)
SMALL = (
    "500 small INSERTs",
    "Query on 500 files",
    "OPTIMIZE",
    "The same query after OPTIMIZE",
)


def bytes_per_row() -> float:
    import duckdb

    with tempfile.TemporaryDirectory() as d:
        n = 200_000
        duckdb.sql(f"COPY ({ROWS.format(rows=n, customers=10**6, start=0, stop=n)}) TO '{d}/x.csv'")
        return (Path(d) / "x.csv").stat().st_size / n


class Step:
    """One step, inside its own process."""

    def __init__(self):
        from litebricks.engine.sql import Ctx
        from litebricks.runtime import Runtime

        self.rt = Runtime.open(os.environ["LITEBRICKS_HOME"], query_timeout_seconds=24 * 3600)
        self.p = self.rt.principal("admin")
        self.ctx = Ctx("main", "bench")

    def sql(self, text: str):
        return self.rt.sql.execute(self.p, text, ctx=self.ctx, record=False)

    def load(self, rows: int) -> None:
        self.sql("CREATE SCHEMA IF NOT EXISTS main.bench")
        customers = max(1000, rows // 30)
        self.sql(
            f"CREATE TABLE customers AS SELECT i AS customer_id, 'city ' || (i % 500) AS city"
            f" FROM range({customers}) t(i)"
        )
        step = 10_000_000
        for start in range(0, rows, step):
            body = ROWS.format(
                rows=rows,
                customers=customers,
                start=start,
                stop=min(rows, start + step),
            )
            self.sql(("INSERT INTO sales " if start else "CREATE TABLE sales AS ") + body)

    def polars(self) -> int | None:
        from litebricks.notebooks.format import Cell
        from litebricks.notebooks.runner import NotebookRunner

        r = NotebookRunner(self.rt, "admin")
        r.ctx = self.ctx
        r.run(Cell("sql", f"SELECT * FROM sales WHERE {WEEK}", "week"), lambda out: None)
        r.run(
            Cell(
                "python",
                "import polars as pl\nweek.group_by('product_id').agg(pl.col('price').sum()).collect().height",
            ),
            lambda o: None,
        )
        r.close()
        return r.python_memory

    def small(self) -> dict:
        times = {}

        def timed(name: str, *statements: str) -> None:
            t = time.perf_counter()
            for s in statements:
                self.sql(s)
            times[name] = time.perf_counter() - t

        insert = "INSERT INTO events SELECT i, 'text ' || i AS s FROM range({}, {}) t(i)"
        self.sql("CREATE TABLE events (id BIGINT, s VARCHAR)")
        timed(SMALL[0], *(insert.format(k * 1000, k * 1000 + 1000) for k in range(200)))
        query = "SELECT count(*), max(s) FROM events"
        for name, st in zip(SMALL[1:], (query, "OPTIMIZE main.bench.events", query), strict=True):
            timed(name, st)
        return times


def run_step(name: str, rows: int) -> None:
    from litebricks.jobs.memory import peak

    s, extra = Step(), {}
    t = time.perf_counter()
    if name == LOAD:
        s.load(rows)
    elif name == POLARS:
        extra["python"] = s.polars()
    elif name == "small":
        extra["times"] = s.small()
    else:
        s.sql(SQL[name])
    print(json.dumps({"seconds": time.perf_counter() - t, "memory": peak(), **extra}))


def child(name: str, rows: int, env: dict) -> dict:
    out = subprocess.run(
        [sys.executable, __file__, "--step", name, "--rows", str(rows)],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    if out.returncode:
        why = (
            "ran out of memory"
            if out.returncode == -9
            else out.stderr.strip().splitlines()[-1].split(": ", 1)[-1][:200]
        )
        return {"failed": why}
    return json.loads(out.stdout.splitlines()[-1])


def show(name: str, r: dict) -> str:
    if "failed" in r:
        return f"| {name} | failed: {r['failed']} | |"
    memory = f"{r['memory'] / 2**30:.1f} GB" + (f" + {r['python'] / 2**30:.1f} GB Python" if r.get("python") else "")
    return f"| {name} | {r['seconds']:.1f} s | {memory} |"


def bench(gb: float, args: argparse.Namespace, home: Path) -> None:
    rows = int(gb * 1e9 / bytes_per_row())
    env = {
        **os.environ,
        "LITEBRICKS_HOME": str(home),
        "LITEBRICKS_DUCKDB_MEMORY_LIMIT": args.memory,
        "LITEBRICKS_DUCKDB_THREADS": str(args.threads),
    }
    loaded = child(LOAD, rows, env)
    size = sum(f.stat().st_size for f in home.rglob("*.parquet"))
    print(f"\n### {gb:g} GB\n\n{rows:,} rows, {size / 1e9:.1f} GB as Delta files\n")
    print(
        "| Step | Time | Most memory |\n|---|---|---|\n" + show(LOAD, loaded),
        flush=True,
    )
    if "failed" in loaded:
        return
    for name in [*SQL, POLARS]:
        repeat = 1 if name.startswith(("Write", "MERGE")) else args.repeat
        done = [child(name, rows, env) for _ in range(repeat)]
        good = [r for r in done if "failed" not in r]
        r = (
            done[0]
            if len(good) < repeat
            else {
                **max(good, key=lambda r: r["memory"]),
                "seconds": statistics.median(r["seconds"] for r in good),
            }
        )
        print(show(name, r), flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sizes", nargs="*", type=float, default=[1], help="GB of CSV text (default 1)")
    ap.add_argument("--memory", default="2GB", help="DuckDB's limit for one task (default 2GB)")
    ap.add_argument("--threads", type=int, default=os.cpu_count())
    ap.add_argument(
        "--repeat",
        type=int,
        default=3,
        help="runs of each query; the middle time counts (default 3)",
    )
    ap.add_argument(
        "--home",
        type=Path,
        help="an empty or new folder for the data (default: a temporary one)",
    )
    ap.add_argument("--small-files", action="store_true", help="only measure compaction")
    ap.add_argument("--step", help=argparse.SUPPRESS)
    ap.add_argument("--rows", type=int, default=0, help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.step:
        return run_step(args.step, args.rows)
    if args.home and args.home.exists() and any(args.home.iterdir()):
        ap.error(f"{args.home} is not empty")
    print(f"{args.threads} threads, DuckDB limit {args.memory}")
    for gb in [0] if args.small_files else args.sizes:
        home = args.home or Path(tempfile.mkdtemp(prefix="litebricks-bench-"))
        try:
            if args.small_files:
                env = {
                    **os.environ,
                    "LITEBRICKS_HOME": str(home),
                    "LITEBRICKS_COMPACT_FILES": "0",
                }
                child(LOAD, 1000, env)
                r = child("small", 0, env)
                print("\n".join(f"| {k} | {v:.2f} s |" for k, v in r.get("times", r).items()))
            else:
                bench(gb, args, home)
        finally:
            shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    main()
