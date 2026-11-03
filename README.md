# LiteBricks

A single-node, Databricks-style lakehouse: **DuckDB** for SQL, **Polars** for DataFrames, **Delta Lake** tables,
a Unity-Catalog-style catalog, a SQL editor, a workspace and jobs that run Python files. No JVM, no cluster.
See [PLAN.md](PLAN.md) for design decisions and honest limits.

## Architecture

One Python process (FastAPI) serves the React UI and the REST API, and runs jobs as subprocesses. SQL goes through DuckDB,
DataFrames through Polars, and tables are Delta Lake directories on local disk. Only the catalog metadata lives in SQLite.

![LiteBricks architecture](docs/architecture.svg)

### Deployment and scale-out

The diagram above is what runs today (one node). The diagram below is the **planned** production layout (P11, **not built yet**):
a master VM runs HTTPS (Caddy), the API/UI/scheduler and Postgres; worker VMs run one container per queue (`default`, `heavy`, ...)
with their own CPU/RAM limits and pull tasks from the master's queue; every VM shares object storage for the Delta tables.

![LiteBricks scale-out architecture (planned)](docs/architecture-scale-out.svg)

| Environment | Provisioned by | Status |
|---|---|---|
| Single node, local | `litebricks serve` | works |
| Non-prod (Docker) | `infrastructure/non-prod/docker-compose.yml`; profiles `dbs` (MySQL, Postgres, SQL Server) and `workers` (queue workers, `LB_*_WORKERS` replicas) | API/UI and `dbs` work; `workers` needs the P11 worker command |
| Prod master VM | `infrastructure/prod/multi-vm/master` (Caddy, API/UI/scheduler, Postgres) | files written; needs P11 |
| Prod worker VMs | `infrastructure/prod/multi-vm/worker` (several queue workers per VM), sizing via `infrastructure/scripts/` | files written; needs P11 |

Step-by-step setup: [infrastructure/README.md](infrastructure/README.md) and [infrastructure/docs/multi-vm-setup.md](infrastructure/docs/multi-vm-setup.md).

| Layer | Technology | Role |
|---|---|---|
| UI | React, TypeScript, Vite, Monaco | Catalog Explorer, SQL Editor, Workspace, Jobs, Connections (Node is build-time only) |
| API | FastAPI + uvicorn | `/api/2.1/unity-catalog/*`, `/api/2.1/jobs/*`, `/api/2.0/sql/*`, `/api/2.0/workspace/*`, `/api/health` |
| Catalog | SQLite (`metastore.db`) | 3-level namespace, grants + inheritance, lineage, audit, connections |
| SQL engine | sqlglot + DuckDB | Parse, check privileges, run over lazy Arrow views of the Delta tables |
| DataFrames | Polars | Spark's role, exposed to scripts through the `litebricks` SDK |
| Storage | Delta Lake (`deltalake`) | ACID, time travel, history; managed and external tables, volumes |
| Jobs | subprocess runner + cron | Multi-task DAG, retries, timeouts, cancel, run-as-owner |

On-disk layout under `<home>` (default `./lb_data`): `metastore.db`, `catalogs/<cat>/<schema>/<table>/`, `volumes/`,
`workspace/`, `runs/<run_id>/<task>.log`, `secret.key`, `admin_token`. Design decisions and limits are in [PLAN.md](PLAN.md).

## Run it

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
cd frontend; npm install; npm run build; cd ..     # builds the UI into src/litebricks/ui/static (needs Node)
.venv\Scripts\python -m litebricks serve           # http://127.0.0.1:8000
```

With Docker instead (see [infrastructure/](infrastructure/README.md); `non-prod/` for dev/demo, `prod/multi-vm/` for the master + worker VM deployment with HTTPS):

```powershell
cd infrastructure\non-prod; copy .env.example .env; docker compose up -d --build
```

To get back to a ~4 MB source-only folder at any time: `scripts\clean.ps1` (dependencies and caches, about 1 GB) or
`scripts\clean.ps1 -All` (also the built UI and local data). Everything it removes is recreated by the steps above.

Load sample data for a demo with `python scripts/seed_demo.py`; the step-by-step script is [docs/DEMO.md](docs/DEMO.md).

Sign in with the admin token in `lb_data/admin_token` (or `litebricks token --user admin`).
For local-only use without login: `litebricks serve --no-auth` (refused on non-loopback hosts).
Data lives in `./lb_data` (override with `--home` or `$LITEBRICKS_HOME`). Node is only needed to build the UI.

## Write a job

Create `Users/<you>/etl/orders.py` in the Workspace, then **Create job** (or `POST /api/2.1/jobs`):

```python
import litebricks as lb

day = lb.param("day", "2024-01-01")
df = lb.sql(f"SELECT * FROM main.default.orders WHERE order_date = '{day}'")   # DuckDB -> Polars
lb.write_table(df, "main.default.orders_daily", mode="overwrite")               # Delta, lineage recorded
```

## Connect to other databases

```python
import litebricks as lb

df = lb.read_sql("sales_mysql", "SELECT * FROM orders WHERE day = '2024-01-01'")   # stored connection -> Polars
lb.write_table(df, "main.default.orders", mode="overwrite")                        # land it in the lakehouse

c = lb.connection("sales_mysql")            # also: c.write(df, "t", if_exists="append"), c.execute("DELETE ...")
tmp = lb.mysql_connection("host", "user", "password", "db")   # ad-hoc (literal password in code: discouraged)
```
Create stored connections in the **Connections** page or with SQL
(`CREATE CONNECTION sales_mysql TYPE mysql OPTIONS (host '...', database '...', user '...', password '...')`).
Passwords are encrypted with the key in `<home>/secret.key` (**back it up**: without it stored passwords are unrecoverable)
and are redacted from query history. Using a connection needs `USE CONNECTION`; creating one needs `CREATE CONNECTION`.

## What works (all covered by tests)

| Area | Status |
|---|---|
| Catalog: catalogs / schemas / managed + external tables / views / volumes | yes |
| Grants (USE CATALOG, USE SCHEMA, SELECT, MODIFY, ...), inheritance, groups, ownership, audit, lineage | yes |
| SQL: SELECT/WITH, CTAS, CREATE TABLE, INSERT, UPDATE, DELETE, TRUNCATE, views, time travel, DESCRIBE/HISTORY, RESTORE, OPTIMIZE, VACUUM, SHOW, USE, GRANT/REVOKE | yes |
| `MERGE`, stored procedures, Spark-only SQL | **no** (clear error) |
| Jobs: multi-task DAG, retries, timeouts, cancel, cron + timezone, logs, run-as-owner | yes |
| UI: categorised sidebar, Catalog Explorer, Connections, SQL Editor, Workspace editor, Jobs / Job runs, History, Compute, Admin; light / dark / system theme | yes |
| Connections to MySQL / SQL Server / PostgreSQL / SQLite (`lb.read_sql`, `lb.connection`, `CREATE CONNECTION`), encrypted secrets | yes (SQLite verified end-to-end; the other three **not yet verified against live servers**) |
| Docker image + compose for non-prod / prod (`infrastructure/`) | written, **not yet built or run** |
| Running scripts from a laptop (remote client), notebooks, Postgres metastore | not yet (see PLAN.md section 8) |

## Tests

```powershell
.venv\Scripts\python -m pytest -o addopts="" --basetemp=C:\lbtmp   # backend (155 tests); short basetemp avoids Windows MAX_PATH errors
cd frontend; npm run typecheck
```

## Security notes

- Catalog privileges are enforced for SQL and the API. A **job is an OS process** with the server's file access,
  so it is not a sandbox against a malicious script; do not give untrusted users the ability to create jobs on a shared host.
- Non-admins can only read/write `Users/<name>/` in the workspace, and a job may only run files from its owner's folder
  (admins: anywhere), which prevents running someone else's editable code with your privileges.
- DuckDB runs with external file access disabled and configuration locked; `/Volumes/...` paths are checked per volume.
- Tokens are stored hashed. Bind to `127.0.0.1` or put it behind HTTPS (TLS is not built in).
