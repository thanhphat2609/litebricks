#!/usr/bin/env python3
"""Run the demo happy path through the REST API and check the result (stdlib only). Used by CI; also handy as a
pre-demo smoke test. It does exactly what docs/DEMO.md does by hand, so if this passes the written steps are sound.

  python verify.py docs                       # no server needed: every etl/*.py and the pipeline YAML must appear verbatim in docs/DEMO.md
  python verify.py run --token lbt_...        # connections -> schemas -> scripts -> YAML job -> run -> row counts -> lineage
                                              # (needs LiteBricks and the three example databases running)
  options: --url http://127.0.0.1:8000, --mysql-pass, --pg-pass, --mssql-pass (defaults match .env.example)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ETL = HERE / "etl"
DEMO_MD = HERE.parents[2] / "docs" / "DEMO.md"
UC = "/api/2.1/unity-catalog"

# name, type, options (host names are the ones on the shared Docker network)
SOURCES = [
    ("shop_mysql", "mysql", {"host": "mysql", "port": 3306, "database": "shop", "user": "lb"}, "mysql"),
    ("crm_postgres", "postgres", {"host": "postgres", "port": 5432, "database": "crm", "user": "lb"}, "pg"),
    ("erp_sqlserver", "sqlserver", {"host": "sqlserver", "port": 1433, "database": "erp", "user": "lb",
                                    "trust_server_certificate": True}, "mssql"),
]
EXPECT = {  # table -> exact row count (the source data is deterministic)
    "main.bronze.shop_orders": 5000, "main.bronze.crm_customers": 400, "main.bronze.erp_products": 40,
    "main.silver.orders": 5000, "main.silver.customers": 300, "main.silver.products": 37,
}


def check_docs() -> int:
    md = DEMO_MD.read_text(encoding="utf-8").replace("\r\n", "\n")
    files = sorted(ETL.glob("*.py")) + sorted(ETL.glob("*.yaml"))
    bad = [p.name for p in files if p.read_text(encoding="utf-8").replace("\r\n", "\n").strip() not in md]
    if bad:
        print("docs/DEMO.md is out of date, these files are not in it verbatim:", ", ".join(bad))
        return 1
    print(f"docs/DEMO.md contains all {len(files)} scripts and pipeline files verbatim")
    return 0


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

    def sql(self, statement: str, schema: str | None = None):
        return self.call("POST", "/api/2.0/sql/statements", {"statement": statement, "catalog": "main", "schema": schema})


def run(a: argparse.Namespace) -> int:
    api = Api(a.url, a.token)
    api.call("GET", "/api/health")
    passwords = {"mysql": a.mysql_pass, "pg": a.pg_pass, "mssql": a.mssql_pass}
    failures: list[str] = []

    print("1. connections")
    for name, ctype, options, pw in SOURCES:
        try:
            api.call("DELETE", f"{UC}/connections/{name}")
        except SystemExit:
            pass
        api.call("POST", f"{UC}/connections",
                 {"name": name, "connection_type": ctype, "options": options, "password": passwords[pw]})
        res = api.call("POST", f"{UC}/connections/{name}/test")
        print(f"   {name:14} {ctype:10} {'OK' if res.get('ok') else 'FAILED: ' + str(res.get('message'))}")
        if not res.get("ok"):
            failures.append(name)
    if failures:
        print("cannot reach:", ", ".join(failures), "- are the example databases up? (docker compose ps -a)")
        return 1

    print("2. schemas")
    for s in ("bronze", "silver", "gold"):
        api.sql(f"CREATE SCHEMA IF NOT EXISTS main.{s}")

    print("3. scripts + job")
    for f in sorted(ETL.glob("*.py")):
        api.call("PUT", "/api/2.0/workspace/file",
                 {"path": f"etl/{f.name}", "content": f.read_text(encoding="utf-8"), "overwrite": True})
    pipeline = (ETL / "lakehouse_demo.yaml").read_text(encoding="utf-8")
    for j in api.call("GET", "/api/2.1/jobs")["jobs"]:          # start clean: a job from an earlier run of this script
        if j["name"] == "lakehouse_demo":
            api.call("DELETE", f"/api/2.1/jobs/{j['id']}")
    api.call("PUT", "/api/2.0/workspace/file", {"path": "jobs/lakehouse_demo.yaml", "content": pipeline, "overwrite": True})
    synced = api.call("POST", "/api/2.1/jobs/yaml/sync", {"path": "jobs/lakehouse_demo.yaml"})   # the YAML is the job
    jid = synced["job"]["id"]
    print(f"   job {jid} from jobs/lakehouse_demo.yaml (version {synced['job']['yaml_sha']})")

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
        print(f"   {t['task_key']:26} {t['status']}")
    if st["status"] != "SUCCESS":
        for t in st["tasks"]:
            if t["status"] != "SUCCESS":
                print(f"--- log of {t['task_key']}")
                print(api.call("GET", f"/api/2.1/jobs/runs/{rid}/tasks/{t['task_key']}/log")["text"][-2500:])
        return 1

    print("5. row counts")
    for table, want in EXPECT.items():
        got = api.sql(f"SELECT count(*) FROM {table}")["rows"][0][0]
        print(f"   {table:28} {got:>6}  (expected {want})  {'ok' if got == want else 'MISMATCH'}")
        if got != want:
            failures.append(table)
    for table in ("main.gold.daily_sales", "main.gold.revenue_by_country"):
        got = api.sql(f"SELECT count(*) FROM {table}")["rows"][0][0]
        print(f"   {table:28} {got:>6}  {'ok' if got > 0 else 'EMPTY'}")
        if not got:
            failures.append(table)
    a_total = api.sql("SELECT round(sum(revenue), 2) FROM main.gold.daily_sales")["rows"][0][0]
    b_total = api.sql("SELECT round(sum(revenue), 2) FROM main.gold.revenue_by_country")["rows"][0][0]
    print(f"   revenue in both gold tables: {a_total} / {b_total}  {'ok' if a_total == b_total else 'MISMATCH'}")
    if a_total != b_total:
        failures.append("gold totals")
    print("6. lineage of the run (Admin > Lineage)")
    lin = {t["task_key"]: t for t in api.call("GET", f"/api/2.0/lineage/runs?job_id={jid}&limit=1")["runs"][0]["tasks"]}
    want = {"bronze_orders": (["connection:shop_mysql"], ["main.bronze.shop_orders"]),
            "bronze_customers": (["connection:crm_postgres"], ["main.bronze.crm_customers"]),
            "bronze_products": (["connection:erp_sqlserver"], ["main.bronze.erp_products"]),
            "silver_orders": (["main.bronze.shop_orders"], ["main.silver.orders"]),
            "gold_daily_sales": (["main.silver.orders", "main.silver.products"], ["main.gold.daily_sales"])}
    for key, (reads, writes) in want.items():
        t = lin.get(key, {})
        ok = t.get("reads") == reads and t.get("writes") == writes and bool(t.get("host")) and bool(t.get("script_sha"))
        print(f"   {key:26} {'ok' if ok else 'MISMATCH ' + str((t.get('reads'), t.get('writes')))}")
        if not ok:
            failures.append(f"lineage {key}")
    print("PASS" if not failures else "FAIL: " + ", ".join(failures))
    return 1 if failures else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("docs")
    r = sub.add_parser("run")
    r.add_argument("--url", default="http://127.0.0.1:8000")
    r.add_argument("--token", required=True)
    r.add_argument("--mysql-pass", default="lb_pw")
    r.add_argument("--pg-pass", default="lb_pw")
    r.add_argument("--mssql-pass", default="Lb_Str0ng_Pw1")
    a = ap.parse_args()
    return check_docs() if a.cmd == "docs" else run(a)


if __name__ == "__main__":
    sys.exit(main())
