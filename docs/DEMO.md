# Demo runbook

About 10 minutes. Everything below was run against a real server; the commands and outputs are the ones you will see.

## Before the demo

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
cd frontend; npm install; npm run build; cd ..          # builds the UI
.venv\Scripts\python -m litebricks serve                 # http://127.0.0.1:8000, leave running
```
In a second terminal:
```powershell
.venv\Scripts\python scripts\seed_demo.py                # loads demo data, runs the pipeline once (~15 s)
type lb_data\admin_token                                 # paste this into the sign-in page
```
Docker instead: `cd infrastructure\non-prod; docker compose up -d --build`, then
`docker compose exec litebricks cat /data/admin_token` and `python scripts\seed_demo.py --token <that token>`.

The seed is safe to re-run (it recreates the demo objects and the `demo_daily_sales` job).

## Script

1. **Catalog Explorer** → `main` → `demo`. Show `customers`, `orders_raw`, `bronze_orders`, `silver_orders`, `gold_daily_sales`, the view
   `top_customers` and the volume `landing`. Open `gold_daily_sales`: schema, history, **lineage** (comes from the pipeline run).
2. **SQL Editor** (catalog `main`, schema `demo`):
   ```sql
   SELECT * FROM top_customers;
   SELECT country, round(sum(revenue), 2) AS revenue FROM gold_daily_sales GROUP BY country ORDER BY revenue DESC;
   DESCRIBE HISTORY gold_daily_sales;
   SELECT count(*) FROM gold_daily_sales VERSION AS OF 0;      -- Delta time travel
   ```
3. **Workspace** → `demo/` → open `03_gold_daily_sales.py`. It is plain Python: `lb.sql(...)` returns a Polars DataFrame, `lb.write_table(...)` writes Delta.
4. **Jobs** → `demo_daily_sales` (3 tasks: bronze → silver → gold, nightly cron, currently paused). **Run now** with the parameter
   `min_amount` = 100 on the gold task, then open the run to show per-task status and logs. Re-run the `gold_daily_sales` count in the SQL Editor to see it drop.
5. **Permissions** (shows Unity-Catalog-style grants; run in a terminal, `$T` = admin token):
   ```bash
   curl -X POST localhost:8000/api/2.0/users  -H "Authorization: Bearer $T" -H "Content-Type: application/json" -d '{"name":"analyst"}'
   curl -X POST localhost:8000/api/2.0/tokens -H "Authorization: Bearer $T" -H "Content-Type: application/json" -d '{"user":"analyst"}'
   ```
   Sign in as `analyst` with the returned token: `SELECT count(*) FROM gold_daily_sales` → *does not have USE CATALOG*. As admin in the SQL Editor:
   ```sql
   GRANT USE CATALOG ON CATALOG main TO analyst;
   GRANT USE SCHEMA ON SCHEMA main.demo TO analyst;
   GRANT SELECT ON TABLE main.demo.gold_daily_sales TO analyst;
   ```
   Now the same query works for `analyst`, while `SELECT * FROM customers` still fails with *does not have SELECT on table*.
6. Optional: **Connections** page → add a SQLite connection (admin only), then `lb.read_sql("name", "SELECT ...")` in a script.

## What to say if asked

- **Not Spark:** DuckDB runs SQL, Polars does DataFrames; there is no PySpark API and no `MERGE INTO` yet (a clear error is returned).
- **Single node:** fine for GB-scale. The queue/worker-VM scale-out is designed (PLAN.md P11, `infrastructure/docs/multi-vm-setup.md`) but **not built**.
- **Jobs are OS processes:** privileges are enforced for SQL and the API, but a job script runs with the server's file access.
- **MySQL / SQL Server / Postgres connections** are implemented but have not been verified against live servers; SQLite is verified end to end.
- **No TLS built in:** put it behind HTTPS (Caddy in `infrastructure/prod/multi-vm/master`) for anything beyond localhost.

## Reset

Stop the server, delete `lb_data\`, start again and re-run the seed. Back up `lb_data\secret.key` first if real connections were stored.
