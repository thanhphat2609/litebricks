#!/usr/bin/env python3
"""Run the demo through the REST API and check the result (stdlib only). Used by CI; also a good test before a live
demo. It does what docs/getting-started/demo.md does by hand: an admin creates the connections, and the user "demo" does
everything else in notebooks.

  python verify.py run --token lbt_...        # the admin token; needs LiteBricks and the three example databases
  running options: --url http://127.0.0.1:8000, --mysql-pass, --pg-pass, --mssql-pass (defaults match .env.example)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from contextlib import suppress
from pathlib import Path

HERE = Path(__file__).resolve().parent
NOTEBOOKS = HERE / "notebooks"
USER, HOME = "demo", "Users/demo"
UC = "/api/2.1/unity-catalog"

# name, type, options (host names are the ones on the shared Docker network)
SOURCES = [
    ("shop_mysql", "mysql", {"host": "mysql", "port": 3306, "database": "shop", "user": "lb"}, "mysql"),
    ("crm_postgres", "postgres", {"host": "postgres", "port": 5432, "database": "crm", "user": "lb"}, "pg"),
    (
        "erp_sqlserver",
        "sqlserver",
        {"host": "sqlserver", "port": 1433, "database": "erp", "user": "lb", "trust_server_certificate": True},
        "mssql",
    ),
]
EXPECT = {  # exact row counts (the source data is deterministic)
    "raw.orders": 5000,
    "raw.customers": 400,
    "raw.products": 40,
    "silver.orders": 5000,
    "silver.customers": 300,
    "silver.products": 37,
}
TASKS = {  # notebook -> the notebooks that must finish first
    "load_orders": [],
    "load_customers": [],
    "load_products": [],
    "clean_orders": ["load_orders"],
    "clean_customers": ["load_customers"],
    "clean_products": ["load_products"],
    "gold_daily_sales": ["clean_orders", "clean_products"],
    "gold_revenue_by_country": ["clean_orders", "clean_customers", "clean_products"],
}


class Api:
    def __init__(self, url: str, token: str):
        self.url, self.token = url.rstrip("/"), token

    def call(self, method: str, path: str, body=None, raw: bytes | None = None, params: str = ""):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(f"{self.url}{path}{params}", data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        if body is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                text = r.read().decode()
                return json.loads(text) if text else {}
        except urllib.error.HTTPError as e:
            raise SystemExit(f"{method} {path} -> HTTP {e.code}: {e.read().decode()[:600]}") from None
        except urllib.error.URLError as e:
            raise SystemExit(f"cannot reach {self.url}: {e.reason}. Is LiteBricks running?") from None

    def sql(self, statement: str, catalog: str = USER):
        return self.call("POST", "/api/2.0/sql/statements", {"statement": statement, "catalog": catalog})


def user_api(admin: Api) -> Api:
    """The user "demo" (created when missing), with their own database."""
    if USER not in {x["name"] for x in admin.call("GET", "/api/2.0/principals")["principals"]}:
        admin.call("POST", "/api/2.0/users", {"name": USER})
    api = Api(
        admin.url,
        admin.call("POST", "/api/2.0/tokens", {"user": USER, "comment": "verify.py", "lifetime_seconds": 3600})[
            "token"
        ],
    )
    database = api.call("GET", "/api/2.0/me")["database"]
    if database != USER:
        raise SystemExit(f"the database of '{USER}' is called '{database}'; the demo notebooks expect '{USER}'")
    return api


def run_open_notebook(api: Api, name: str) -> bool:
    """Open one notebook and press "Run all"."""
    path = f"{HOME}/{name}.nb.py"
    cells = api.call("GET", f"/api/2.0/notebooks?path={path}")["cells"]
    body = [{"id": str(i), **{k: c[k] for k in ("kind", "source", "name", "connection")}} for i, c in enumerate(cells)]
    state = api.call("POST", "/api/2.0/notebooks/run", {"path": path, "cells": body})
    for _ in range(240):
        if not any(c["status"] in ("QUEUED", "RUNNING") for c in state["cells"]):
            break
        time.sleep(0.5)
        state = api.call("GET", f"/api/2.0/notebooks/state?path={path}")
    for c in state["cells"]:
        print(f"   cell {c['id']}  {c['status']}")
        if c["status"] != "SUCCESS":
            print(json.dumps(c["outputs"], indent=2)[-2500:])
    api.call("POST", "/api/2.0/notebooks/restart", {"path": path})
    return all(c["status"] == "SUCCESS" for c in state["cells"])


def run(a: argparse.Namespace) -> int:
    admin = Api(a.url, a.token)
    admin.call("GET", "/api/health")
    api = user_api(admin)
    passwords = {"mysql": a.mysql_pass, "pg": a.pg_pass, "mssql": a.mssql_pass}
    failures: list[str] = []

    print("1. connections (admin), shared with the user")
    for name, ctype, options, pw in SOURCES:
        with suppress(SystemExit):
            admin.call("DELETE", f"{UC}/connections/{name}")
        admin.call(
            "POST",
            f"{UC}/connections",
            {"name": name, "connection_type": ctype, "options": options, "password": passwords[pw]},
        )
        res = admin.call("POST", f"{UC}/connections/{name}/test")
        print(f"   {name:14} {ctype:10} {'OK' if res.get('ok') else 'FAILED: ' + str(res.get('message'))}")
        if not res.get("ok"):
            failures.append(name)
        admin.sql(f"GRANT USE CONNECTION ON CONNECTION {name} TO {USER}", "main")
    if failures:
        print("cannot reach:", ", ".join(failures), "- are the example databases up? (docker compose ps -a)")
        return 1

    print("2. notebooks")
    for name in TASKS:
        text = (NOTEBOOKS / f"{name}.nb.py").read_text(encoding="utf-8")
        api.call("PUT", "/api/2.0/workspace/file", {"path": f"{HOME}/{name}.nb.py", "content": text, "overwrite": True})
    print("   open load_orders and run all cells")
    if not run_open_notebook(api, "load_orders"):
        return 1

    print("3. job")
    for j in api.call("GET", "/api/2.1/jobs")["jobs"]:  # start clean: a job from an earlier run of this script
        if j["name"] == "lakehouse_demo":
            api.call("DELETE", f"/api/2.1/jobs/{j['id']}")
    jid = api.call(
        "POST",
        "/api/2.1/jobs",
        {
            "name": "lakehouse_demo",
            "schedule": {"cron": "0 2 * * *", "timezone": "UTC", "paused": True},
            "tasks": [{"task_key": n, "file_path": f"{HOME}/{n}.nb.py", "depends_on": d} for n, d in TASKS.items()],
        },
    )["id"]

    print("4. run", end=" ", flush=True)
    rid = api.call("POST", f"/api/2.1/jobs/{jid}/run-now", {"parameters": {}})["id"]
    st = {"status": "PENDING", "tasks": []}
    for _ in range(900):
        st = api.call("GET", f"/api/2.1/jobs/runs/{rid}")
        if st["status"] not in ("PENDING", "RUNNING"):
            break
        time.sleep(1)
    print(st["status"])
    for t in st["tasks"]:
        checks = "".join(f"  check {c['name']}: {c['bad_rows']} bad rows" for c in t["checks"])
        print(f"   {t['task_key']:26} {t['status']:10} {t['engines'] or ''}{checks}")
    if st["status"] != "SUCCESS":
        for t in st["tasks"]:
            if t["status"] != "SUCCESS":
                print(f"--- log of {t['task_key']}")
                print(api.call("GET", f"/api/2.1/jobs/runs/{rid}/tasks/{t['task_key']}/log")["text"][-2500:])
        return 1

    if sum(len(t["checks"]) for t in st["tasks"]) != 2:
        failures.append("data checks")

    print("5. row counts")
    for table, want in EXPECT.items():
        got = api.sql(f"SELECT count(*) FROM {table}")["rows"][0][0]
        print(f"   {table:28} {got:>6}  (expected {want})  {'ok' if got == want else 'MISMATCH'}")
        if got != want:
            failures.append(table)
    for table in ("gold.daily_sales", "gold.revenue_by_country"):
        got = api.sql(f"SELECT count(*) FROM {table}")["rows"][0][0]
        print(f"   {table:28} {got:>6}  {'ok' if got > 0 else 'EMPTY'}")
        if not got:
            failures.append(table)
    a_total = api.sql("SELECT round(sum(revenue), 2) FROM gold.daily_sales")["rows"][0][0]
    b_total = api.sql("SELECT round(sum(revenue), 2) FROM gold.revenue_by_country")["rows"][0][0]
    print(f"   revenue in both gold tables: {a_total} / {b_total}  {'ok' if a_total == b_total else 'MISMATCH'}")
    if a_total != b_total:
        failures.append("gold totals")
    print("6. lineage of the run (Admin > Lineage)")
    lin = {
        t["task_key"]: t for t in admin.call("GET", f"/api/2.0/lineage/runs?job_id={jid}&limit=1")["runs"][0]["tasks"]
    }
    want = {
        "load_orders": (
            ["connection:shop_mysql", "volume:demo.raw.files"],
            ["demo.raw.orders", "volume:demo.raw.files"],
        ),
        "load_customers": (["connection:crm_postgres"], ["demo.raw.customers"]),
        "load_products": (["connection:erp_sqlserver"], ["demo.raw.products"]),
        "clean_orders": (["demo.raw.orders"], ["demo.silver.orders"]),
        "clean_customers": (["demo.raw.customers"], ["demo.silver.customers"]),
        "gold_daily_sales": (["demo.silver.orders", "demo.silver.products"], ["demo.gold.daily_sales"]),
    }
    for key, (reads, writes) in want.items():
        t = lin.get(key, {})
        ok = (
            (sorted(t.get("reads", [])), sorted(t.get("writes", []))) == (reads, writes)
            and bool(t.get("host"))
            and bool(t.get("script_sha"))
        )
        print(f"   {key:26} {'ok' if ok else 'MISMATCH ' + str((t.get('reads'), t.get('writes')))}")
        if not ok:
            failures.append(f"lineage {key}")
    print("PASS" if not failures else "FAIL: " + ", ".join(failures))
    return 1 if failures else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--url", default="http://127.0.0.1:8000")
    r.add_argument("--token", required=True)
    r.add_argument("--mysql-pass", default="lb_pw")
    r.add_argument("--pg-pass", default="lb_pw")
    r.add_argument("--mssql-pass", default="Lb_Str0ng_Pw1")
    a = ap.parse_args()
    return run(a)


if __name__ == "__main__":
    sys.exit(main())
