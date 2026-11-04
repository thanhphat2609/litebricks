# LiteBricks

A single-node, Databricks-style lakehouse: **DuckDB** for SQL, **Polars** for DataFrames, **Delta Lake** tables,
a Unity-Catalog-style catalog, a SQL editor, a workspace and jobs that run Python files. No JVM, no cluster.
See [PLAN.md](PLAN.md) for design decisions and honest limits.

## Architecture

![LiteBricks production architecture](docs/architecture.svg)

Users reach a **master VM** over HTTPS (Caddy). The master runs the LiteBricks server (FastAPI, React UI, scheduler, with auth, catalog,
SQL, jobs, workspace and connections services) and Postgres. **Worker VMs** run one container per named queue (`default`, `heavy`, ...)
with their own CPU/RAM limits, pull tasks from the master's queue, and read and write Delta tables in shared object storage.
SQL goes through DuckDB and DataFrames through Polars.

**Status:** today (v0.1.0) the whole master box runs as one process on one machine, with SQLite for the catalog and Delta tables on local disk,
and jobs run as subprocesses on that machine. **Delta tables can already live in Azure Blob Storage** (`LITEBRICKS_STORAGE_URI=az://...`, see below); Postgres and the queues and worker VMs are the planned P11 work
([PLAN.md](PLAN.md)); the Docker files for them are in [infrastructure/](infrastructure/README.md) but need that code before they run
(setup: [multi-vm-setup.md](infrastructure/docs/multi-vm-setup.md)).

| Layer | Technology | Role |
|---|---|---|
| UI | React, TypeScript, Vite, Monaco | Catalog Explorer, SQL Editor, Workspace, Jobs, Connections (Node is build-time only) |
| API | FastAPI + uvicorn | `/api/2.1/unity-catalog/*`, `/api/2.1/jobs/*`, `/api/2.0/sql/*`, `/api/2.0/workspace/*`, `/api/health` |
| Catalog | SQLite (`metastore.db`) today, Postgres planned | 3-level namespace, grants + inheritance, lineage, audit, connections |
| SQL engine | sqlglot + DuckDB | Parse, check privileges, run over lazy Arrow views of the Delta tables |
| DataFrames | Polars | Spark's role, exposed to scripts through the `litebricks` SDK |
| Storage | Delta Lake (`deltalake`) on local disk or **Azure Blob** | ACID, time travel, history; managed and external tables, volumes |
| Jobs | subprocess runner + cron | Multi-task DAG, retries, timeouts, cancel, run-as-owner |

On-disk layout under `<home>` (default `./lb_data`): `metastore.db`, `catalogs/<cat>/<schema>/<table>/` (only when no blob storage is configured; with blob, also `volumes/`, `workspace/` and `runs/` live there and `<home>` holds only scratch/cache),
`workspace/`, `runs/<run_id>/<task>.log`, `secret.key`, `admin_token`. Design decisions and limits are in [PLAN.md](PLAN.md).

## Run it

**The demo and every shared environment run in Docker only**, so a laptop, a Codespace and a VM behave the same
(see [infrastructure/](infrastructure/README.md); `non-prod/` for dev and demo, `prod/multi-vm/` for the master + worker VM deployment with HTTPS):

```powershell
cd infrastructure
on-prod; copy .env.example .env; docker compose up -d --build     # LiteBricks + Azurite, http://127.0.0.1:8000
```

**GitHub Codespaces:** open the repo in a Codespace (4 cores / 16 GB or larger). [.devcontainer/devcontainer.json](.devcontainer/devcontainer.json) installs Docker, then starts the same compose files
(LiteBricks + Azurite blob storage, then the three source databases), so the demo there also stores everything in blob. Follow [docs/DEMO.md](docs/DEMO.md) Part B once the port 8000 tab opens;
the sign-in token is `docker compose exec litebricks cat /data/admin_token` in `infrastructure/non-prod`. **Not yet run in a Codespace.**

Developing the code itself (not for demos) can use a native Python environment; it needs Node to build the UI:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
cd frontend; npm install; npm run build; cd ..     # builds the UI into src/litebricks/ui/static (needs Node)
.venv\Scripts\python -m litebricks serve           # http://127.0.0.1:8000, tables on local disk unless LITEBRICKS_STORAGE_URI is set
```

To get back to a ~4 MB source-only folder at any time: `scripts\clean.ps1` (dependencies and caches, about 1 GB) or
`scripts\clean.ps1 -All` (also the built UI and local data). Everything it removes is recreated by the steps above.

### Storage: Azure Blob in every environment

Set `LITEBRICKS_STORAGE_URI=az://<container>[/<prefix>]` and **everything durable** is stored in Azure Blob under that prefix: managed Delta tables (`catalogs/<cat>/<schema>/<table>/`),
the workspace (`workspace/...`: your `.py` and YAML files), volumes (`volumes/<cat>/<schema>/<vol>/`) and run logs (`runs/<run_id>/<task>.log`).
Without it, all of that stays on local disk under `<home>` (the default, and what a bare `litebricks serve` does). Credentials are the same variables everywhere:

| Environment | `AZURE_STORAGE_*` |
|---|---|
| Docker (`infrastructure/non-prod`) | the **Azurite** emulator is started by the compose file; the values are already in `.env.example` |
| Native development and tests (not for demos) | `npx azurite-blob --skipApiVersionCheck`, then `AZURE_STORAGE_CONNECTION_STRING=UseDevelopmentStorage=true` |
| Real Azure storage account (plain Blob, hierarchical namespace off) | `AZURE_STORAGE_CONNECTION_STRING`, or `AZURE_STORAGE_ACCOUNT_NAME` plus `AZURE_STORAGE_ACCOUNT_KEY` / `AZURE_STORAGE_SAS_TOKEN`, or only the account name to use the VM's managed identity |

Tested against Azurite: the whole backend suite passes with everything on blob (`LITEBRICKS_TEST_AZURE=all pytest`). **Not tested on a real Azure account or with a managed identity.**
A node keeps only scratch copies: a task's script folder is copied to `<home>/scratch` while it runs, a volume is mirrored into `<home>/cache` when read or written (limit 2000 files / 2 GB per volume;
writes are uploaded when the script exits), and a run log is uploaded when a task attempt ends (so the live tail of a running task is only visible on the node running it). External volumes must be local paths.
YAML pipelines and the Admin lineage view are the next P11a steps ([PLAN.md](PLAN.md)).

The demo (MySQL, PostgreSQL and SQL Server sources, bronze/silver/gold ETL) is step by step in [docs/DEMO.md](docs/DEMO.md); the databases and scripts are in [infrastructure/non-prod/example-sources](infrastructure/non-prod/example-sources).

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
| Connections to MySQL / SQL Server / PostgreSQL / SQLite (`lb.read_sql`, `lb.connection`, `CREATE CONNECTION`), encrypted secrets | yes. CI runs the demo path (create connection, test, read, land in Delta) against real MySQL, PostgreSQL and SQL Server containers; **partitioned reads, write-back to a source and special-character passwords are verified only against SQLite** |
| Tables, workspace, volumes and run logs on Azure Blob (Azurite) | yes: whole suite passes with `LITEBRICKS_TEST_AZURE=all`; a real storage account, a managed identity and a Codespace are **not yet tested** |
| Docker image (`infrastructure/docker`) and non-prod compose | image built and started with the seed in CI; compose scaling/`workers` profile **not run on a Docker machine**; prod multi-VM files **not run** |
| Running scripts from a laptop (remote client, P8), notebooks and `MERGE` (P10) | not yet |
| Postgres metastore, queues and worker VMs (P11); per-user blob workspace layout, YAML pipelines and the Admin run-lineage view (P11a) | not yet: designed in [PLAN.md](PLAN.md) section 8 |

## Tests

```powershell
.venv\Scripts\python -m pytest -o addopts="" --basetemp=C:\lbtmp   # backend (172 tests; 8 need Azurite and skip without it, set LITEBRICKS_TEST_AZURE=1; =all runs everything on blob); short basetemp avoids Windows MAX_PATH errors
cd frontend; npm run typecheck
```

## Security notes

- Catalog privileges are enforced for SQL and the API. A **job is an OS process** with the server's file access,
  so it is not a sandbox against a malicious script; do not give untrusted users the ability to create jobs on a shared host.
- Non-admins can only read/write `Users/<name>/` in the workspace, and a job may only run files from its owner's folder
  (admins: anywhere), which prevents running someone else's editable code with your privileges.
- DuckDB runs with external file access disabled and configuration locked; `/Volumes/...` paths are checked per volume.
- Tokens are stored hashed. Bind to `127.0.0.1` or put it behind HTTPS (TLS is not built in).
