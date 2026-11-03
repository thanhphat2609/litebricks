# Demo runbook

Everything in the script was run against a real server (local Python); the Docker image and seed were run in CI. Part A and the compose files themselves were not run on a Docker machine by the author, so rehearse Part A once.

## Part A. Set up the non-prod Docker stack (do this the day before, ~10 min, mostly the first build)

| # | Step | Command (PowerShell, repo root) | You should see |
|---|---|---|---|
| 1 | Prerequisites | Docker Desktop running (give it >= 4 GB RAM), Python 3 for the seed script, port 8000 free | `docker version` prints client and server |
| 2 | Get the code | `git clone https://github.com/thanhphat2609/litebricks; cd litebricks\infrastructure\non-prod` | |
| 3 | Config | `copy .env.example .env` | nothing to edit for the demo |
| 4 | Build and start | `docker compose up -d --build` | first build takes several minutes (Node builds the UI, then pip installs) |
| 5 | Wait for healthy | `docker compose ps` | `litebricks` shows `healthy` (up to ~30 s after start) |
| 6 | Get the sign-in token | `docker compose exec litebricks cat /data/admin_token` | a string starting `lbt_`; copy it |
| 7 | Load demo data | `cd ..\..; python scripts\seed_demo.py --token <token>` | ends with `running the pipeline once ... SUCCESS` and `gold_daily_sales: 90 rows` |
| 8 | Check in the browser | open http://127.0.0.1:8000, paste the token | the app opens; Catalog shows `main` > `demo` |

If port 8000 is taken, set `LB_PORT=8080` in `.env` and add `--url http://127.0.0.1:8080` to the seed command.
The seed is safe to re-run (it recreates the demo objects and the `demo_daily_sales` job).
**Do not start the `workers` profile for the demo:** it needs the `litebricks worker` command, which is not built yet.

Without Docker (local Python): `python -m venv .venv`, `.venv\Scripts\python -m pip install -e ".[dev]"`, `cd frontend; npm install; npm run build; cd ..`,
`.venv\Scripts\python -m litebricks serve`, then in a second terminal `.venv\Scripts\python scripts\seed_demo.py` (token in `lb_data\admin_token`).

## Part B. Presenting (about 10 minutes)

Have ready: the browser signed in, a terminal in the repo root, and the admin token pasted somewhere you can copy from.

| Time | Step | What to do | Message |
|---|---|---|---|
| 0:00 | Intro | Show the architecture diagram (README) | One process: UI + API + DuckDB + Polars + Delta. Databricks concepts, no cluster, no JVM |
| 1:00 | 1. Catalog | Steps 1 below | Unity-Catalog-style 3-level namespace, lineage recorded automatically |
| 2:30 | 2. SQL | Step 2 | Real SQL on Delta tables, history and time travel |
| 4:30 | 3. Code | Step 3 | Jobs are plain Python files using `lb.sql` / `lb.write_table` |
| 5:30 | 4. Jobs | Step 4 | DAG, parameters, per-task logs, cron |
| 7:30 | 5. Permissions | Step 5 | Grants enforced on SQL and the API |
| 9:00 | Close | "What to say if asked" below | What is built, what is designed (scale-out), what is not verified |

If something fails live: re-run the seed (step 7) and refresh; `docker compose restart litebricks` is the next fix; `docker compose down -v` then Part A is the full reset.

## Part D. "How many workers can we run?" (capacity demo)

1. `python infrastructure\scripts\worker_capacity.py` shows the machine (as Docker sees it) and the maximum workers per queue for the default slices.
2. Try plans: `... --workers default=3,heavy=1` prints FITS or DOES NOT FIT and the parallel task count (workers x concurrency).
3. Change the counts in `infrastructure\non-prod\.env` (`LB_DEFAULT_WORKERS`, `LB_HEAVY_WORKERS`) or per run with
   `docker compose --profile workers up -d --scale worker-heavy=3`, then `docker compose ps` lists each worker container.
4. Message: queues are pools; capacity grows by adding workers (same VM now, more VMs in prod) and each worker has hard CPU/RAM limits.

**Be upfront:** the containers start but exit until the `litebricks worker` command (PLAN.md P11) is implemented, so this shows the sizing and
scaling mechanics, not jobs actually being routed to queues.

## Part C. Optional extras (only if rehearsed)

- **Real databases:** `docker compose --profile dbs up -d` starts MySQL, Postgres and SQL Server (credentials in `.env`). Add a connection in the
  Connections page with host `mysql` / `postgres` / `sqlserver`. These are **not yet verified**, so rehearse before showing them.
- **Scale-out story:** show `infrastructure/docs/multi-vm-setup.md` and PLAN.md P11 as the design; say clearly it is not implemented.

## Script (the content of Part B)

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
