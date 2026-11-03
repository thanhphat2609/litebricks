#!/usr/bin/env python3
"""Load demo data into a running LiteBricks server through its REST API (stdlib only, safe to re-run).

  python scripts/seed_demo.py                                  # http://127.0.0.1:8000, token from lb_data/admin_token
  python scripts/seed_demo.py --url http://host:8000 --token lbt_...
  docker compose exec litebricks cat /data/admin_token         # token when running in Docker

Creates in catalog `main`, schema `demo`: customers, orders_raw, a volume with a CSV, a view, and the job
`demo_daily_sales` (bronze -> silver -> gold, three tasks) which is run once so every page has content.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

CUSTOMERS = """CREATE OR REPLACE TABLE customers AS
SELECT i AS customer_id, 'Customer ' || i AS name,
       (['VN','US','SG','JP','DE'])[1 + i % 5] AS country
FROM range(1, 201) t(i)"""

ORDERS = """CREATE OR REPLACE TABLE orders_raw AS
SELECT i AS order_id, 1 + (i * 37) % 200 AS customer_id,
       DATE '2024-01-01' + CAST(i % 90 AS INTEGER) AS order_date,
       round(5 + (i * 7919 % 49500) / 100.0, 2) AS amount
FROM range(1, 2001) t(i)"""

VIEW = """CREATE OR REPLACE VIEW top_customers AS
SELECT c.customer_id, c.name, c.country, round(sum(o.amount), 2) AS revenue
FROM main.demo.orders_raw o JOIN main.demo.customers c USING (customer_id)
GROUP BY ALL ORDER BY revenue DESC LIMIT 10"""

SCRIPTS = {
    "demo/01_bronze_orders.py": '''import litebricks as lb

# Bronze: raw orders, de-duplicated and typed.
df = lb.sql("SELECT DISTINCT order_id, customer_id, order_date, amount FROM main.demo.orders_raw")
print("bronze rows:", df.height)
lb.write_table(df, "main.demo.bronze_orders", mode="overwrite")
''',
    "demo/02_silver_orders.py": '''import litebricks as lb

# Silver: orders enriched with the customer's country.
df = lb.sql("""
    SELECT o.order_id, o.order_date, o.amount, c.customer_id, c.name AS customer, c.country
    FROM main.demo.bronze_orders o JOIN main.demo.customers c USING (customer_id)
""")
print("silver rows:", df.height)
lb.write_table(df, "main.demo.silver_orders", mode="overwrite")
''',
    "demo/03_gold_daily_sales.py": '''import litebricks as lb

# Gold: daily sales per country. Parameter `min_amount` filters out small orders.
min_amount = float(lb.param("min_amount", 0))
df = lb.sql(f"""
    SELECT order_date, country, count(*) AS orders, round(sum(amount), 2) AS revenue
    FROM main.demo.silver_orders WHERE amount >= {min_amount}
    GROUP BY order_date, country ORDER BY order_date, country
""")
print("gold rows:", df.height, "min_amount:", min_amount)
lb.write_table(df, "main.demo.gold_daily_sales", mode="overwrite")
''',
}

JOB = {
    "name": "demo_daily_sales",
    "description": "Demo medallion pipeline: bronze -> silver -> gold",
    "tasks": [
        {"task_key": "bronze", "file_path": "demo/01_bronze_orders.py"},
        {"task_key": "silver", "file_path": "demo/02_silver_orders.py", "depends_on": ["bronze"]},
        {"task_key": "gold", "file_path": "demo/03_gold_daily_sales.py", "depends_on": ["silver"],
         "parameters": {"min_amount": 0}},
    ],
    "schedule": {"cron": "0 2 * * *", "timezone": "Asia/Ho_Chi_Minh", "paused": True},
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
            with urllib.request.urlopen(req, timeout=120) as r:
                text = r.read().decode()
                return json.loads(text) if text else {}
        except urllib.error.HTTPError as e:
            raise SystemExit(f"{method} {path} -> HTTP {e.code}: {e.read().decode()[:400]}") from None
        except urllib.error.URLError as e:
            raise SystemExit(f"cannot reach {self.url}: {e.reason}. Is the server running?") from None

    def sql(self, statement: str, catalog: str = "main", schema: str | None = "demo"):
        return self.call("POST", "/api/2.0/sql/statements",
                         {"statement": statement, "catalog": catalog, "schema": schema})


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--token", help="admin token (default: ./lb_data/admin_token)")
    a = ap.parse_args()
    token = a.token or ""
    if not token:
        f = Path("lb_data/admin_token")
        if not f.is_file():
            raise SystemExit("no --token given and lb_data/admin_token not found")
        token = f.read_text(encoding="utf-8").strip()
    api = Api(a.url, token)
    api.call("GET", "/api/health")

    print("schema + tables")
    api.sql("CREATE SCHEMA IF NOT EXISTS main.demo", schema=None)
    api.sql(CUSTOMERS)
    api.sql(ORDERS)
    api.sql(VIEW)

    print("volume + csv")
    api.sql("CREATE VOLUME IF NOT EXISTS landing")
    csv = "city,country\nHanoi,VN\nSaigon,VN\nSingapore,SG\nTokyo,JP\nBerlin,DE\n".encode()
    api.call("PUT", "/api/2.0/fs/upload", raw=csv, params="?path=/Volumes/main/demo/landing/cities.csv")

    print("workspace scripts + job")
    for path, content in SCRIPTS.items():
        api.call("PUT", "/api/2.0/workspace/file", {"path": path, "content": content, "overwrite": True})
    existing = [j for j in api.call("GET", "/api/2.1/jobs")["jobs"] if j["name"] == JOB["name"]]
    for j in existing:                                       # re-seeding replaces the demo job
        api.call("DELETE", f"/api/2.1/jobs/{j['id']}")
    job = api.call("POST", "/api/2.1/jobs", JOB)

    print("running the pipeline once ...", end=" ", flush=True)
    run = api.call("POST", f"/api/2.1/jobs/{job['id']}/run-now", {"parameters": {}})
    for _ in range(600):
        st = api.call("GET", f"/api/2.1/jobs/runs/{run['id']}")
        if st["status"] not in ("PENDING", "RUNNING"):
            break
        time.sleep(0.5)
    print(st["status"])
    if st["status"] != "SUCCESS":
        for t in st["tasks"]:
            print(f"--- {t['task_key']} [{t['status']}]")
            print(api.call("GET", f"/api/2.1/jobs/runs/{run['id']}/tasks/{t['task_key']}/log")["text"])
        return 1

    rows = api.sql("SELECT count(*) AS n, round(sum(revenue), 2) AS revenue FROM gold_daily_sales")["rows"][0]
    print(f"gold_daily_sales: {rows[0]} rows, revenue {rows[1]}")
    print(f"\nDone. Open {a.url}  ->  Catalog: main.demo | SQL Editor | Jobs: demo_daily_sales")
    return 0


if __name__ == "__main__":
    sys.exit(main())
