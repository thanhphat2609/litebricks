# LiteBricks

A single-node, Databricks-style lakehouse: **DuckDB** for SQL, **Polars** for DataFrames, **Delta Lake** tables,
a Unity-Catalog-style catalog, a SQL editor, notebooks with SQL and Python cells, and jobs. No JVM, no cluster.
See [PLAN.md](PLAN.md) for design decisions and honest limits.

## Architecture

![LiteBricks production architecture](docs/architecture.svg)

Users reach a **master VM** over HTTPS (Caddy). The master runs the LiteBricks server (FastAPI, React UI, scheduler, with auth, catalog,
SQL, jobs, workspace and connections services) and Postgres. **Worker VMs** run one container per named queue (`etl`, `heavy`, ...)
with their own CPU/RAM limits, pull tasks from the master's queue, and read and write Delta tables in shared object storage.
SQL goes through DuckDB and DataFrames through Polars.

**Status:** today everything runs on **one VM**: one server with SQLite for the catalog, and one worker per queue (separate containers in Docker; inside the server with a bare `litebricks serve`).
**Tables, the workspace, volumes and run logs can already live in Azure Blob Storage** (`LITEBRICKS_STORAGE_URI=az://...`, see below; local disk when unset); Postgres and worker VMs are planned (P11 in
[PLAN.md](PLAN.md)); the Docker files for them are in [infrastructure/](infrastructure/README.md) but need that code before they run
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
YAML pipelines and the Admin lineage view are built (see below and [PLAN.md](PLAN.md)).

The demo (MySQL, PostgreSQL and SQL Server sources, bronze/silver/gold ETL) is step by step in [docs/DEMO.md](docs/DEMO.md); the databases and scripts are in [infrastructure/non-prod/example-sources](infrastructure/non-prod/example-sources).

### Sign in

- **Demo (Docker non-prod, Codespaces):** email sign-in, enabled by `LITEBRICKS_AUTH_MODE=email` in `infrastructure/non-prod/.env`. `admin@gmail.com` opens the Admin pages. Any other Gmail address is asked
  "What should we call you?" once; the name is saved with the email, so the next sign-in with that email is recognised. The name becomes the storage name in lower case with underscores
  (`Thanh Phat` -> `thanh_phat`, files under `Users/thanh_phat/`, in blob `workspace/Users/thanh_phat/`). Names are unique: if another email already has that name (`thanh phat` counts as the same) the user is
  told to choose another. Gmail dots and `+tags` are ignored (`t.hanh+x@gmail.com` is `thanh@gmail.com`). The first sign-in also creates the user's own database (below).
  **This mode does not verify that the person owns the address**, so anyone who types the admin address becomes admin: use it only on a private demo. Real verification (Google Sign-In) is not built.
  Settings: `LITEBRICKS_AUTH_MODE`, `LITEBRICKS_ADMIN_EMAIL`, `LITEBRICKS_ALLOWED_EMAIL_DOMAINS`.
- **Everywhere else (default, and production):** personal access tokens. The admin token is in `lb_data/admin_token` (or `litebricks token --user admin`); the sign-in page has "Use an access token instead".

### My workspace, my database

Every user gets two things at the first sign-in, without an admin:

- a **code folder** `Users/<name>/` that only they (and admins) can open;
- a **database**: a catalog named after them with the schemas `raw`, `silver` and `gold`. They own it, so they can create tables in it. Nobody else (except admins) sees it.
  If the name is already a catalog it becomes `<name>_2`; an SQL keyword gets `_db` (`select` -> `select_db`).

To share: **Catalog > a catalog, schema or table > Permissions > Share**. That grants `USE CATALOG`, `USE SCHEMA` and `SELECT` in one step (SQL `GRANT` works too).
Shared data appears under **Shared with me**. New users have no access to `main` until an admin shares it.

For local-only use without login: `litebricks serve --no-auth` (refused on non-loopback hosts).
Data lives in `./lb_data` (override with `--home` or `$LITEBRICKS_HOME`). Node is only needed to build the UI.

## Notebooks

**Workspace > New notebook.** A notebook has SQL and Python cells, and every cell shows the engine that runs it:

| Cell | Engine | Use it to |
|---|---|---|
| SQL | **DuckDB** | read and write tables, load files, build models |
| SQL with *Run in* set to a connection | that database (MySQL, PostgreSQL, SQL Server, SQLite) | read from a source system |
| Python | **Polars** (plain Polars code, no LiteBricks library) | transform data, call an API, anything Python can do |

Cells share their results by name:

- Give a SQL cell a **result name** and Python cells get it as a Polars `LazyFrame`.
- SQL cells can read any Polars frame by its name: `CREATE OR REPLACE TABLE gold.top AS SELECT * FROM top`.
- Tables are read and written in SQL cells. That is how permissions and lineage work without a library.

Names without a database mean your own: `silver.orders` is `<you>.silver.orders`. Load data the way you like, for example one Parquet folder per day:

```sql
COPY orders TO '/Volumes/<you>/raw/files/orders/ingestion_date=:run_date/orders.parquet' (FORMAT parquet)
```

An open notebook is its own process that keeps its variables. **Stop** ends the running cell, **Restart** forgets the variables, and after 30 minutes without use it is closed
(results stay visible). The file (`orders.nb.py`) is plain text in the `# %%` format, so it works in git and in other editors. Example notebooks: [the demo](docs/DEMO.md).

### Parameters and checks

- **Parameters:** `:name` in SQL and `params["name"]` in Python. `run_date` (the day of the run, `2026-12-22`) is always there. For a default value write
  `params.setdefault("country", "VN")` in a Python cell; a value set on the job wins. Parameters also work inside `'/Volumes/...'` paths.
- **Check cells** are queries for bad rows. A check passes when there are none; otherwise it shows the rows and the notebook stops with an error.

## Jobs

A job runs notebooks in the order you draw: **Jobs > Create job**, add tasks, choose a notebook for each and tick what it runs after.
Tasks that do not wait for each other run at the same time. Everything is set in the page: schedule, parameters, and per task the queue, retries and timeout.

- **Run page:** the graph with status, engines and data checks, and a log of every cell with its result.
- **Repair run** runs only the failed and skipped tasks of a run again, with the same parameters.
- **Run with parameters:** change `run_date` to load an old day again.
- **Lineage** shows which notebook and cell wrote a table. Notebooks pass data to each other through tables.

### Queues and workers

Each task waits in a **queue** (`etl` by default, `heavy` for big ones; choose it per task in the job editor) until a worker of that queue has a free slot.
Runs over the job's *max concurrent runs* wait their turn. If a worker dies, its task is queued again after 30 seconds, so **writes must be safe to repeat**
(replace or `MERGE`, not a blind append). Open notebooks use their own queue, `interactive`. **Compute** shows the queues and workers.

`litebricks serve` runs tasks itself. To use separate workers, start the server with `LITEBRICKS_EXECUTION=queue` and run
`litebricks worker --queue etl --concurrency 2` next to it (same `--home`; the Docker setup does this for you). Limits:

| Variable | Default | Meaning |
|---|---|---|
| `LITEBRICKS_QUEUES` | `etl,heavy` | the allowed queues; the first is the default |
| `LITEBRICKS_MAX_PARALLEL_TASKS` | `4` | tasks at once inside `litebricks serve` |
| `LITEBRICKS_DUCKDB_MEMORY_LIMIT`, `LITEBRICKS_DUCKDB_THREADS` | `2GB`, `4` | per query and per task; the thread limit also applies to Polars |
| `LITEBRICKS_MAX_NOTEBOOKS` | `8` | notebooks open at once inside `litebricks serve` (a separate worker uses its `--concurrency`) |
| `LITEBRICKS_NOTEBOOK_IDLE_MINUTES` | `30` | close a notebook that is not used for this long |
| `LITEBRICKS_LEASE_SECONDS` | `30` | a worker silent for this long is treated as dead |

## Older ways: YAML pipelines and the `litebricks` library

These keep working for existing jobs, but get no new features. Use notebooks for new work.

A pipeline is a YAML file in the workspace (for example `Users/<you>/jobs/daily.yaml`) and the file is the source of truth for its job:

```yaml
name: daily_orders
schedule: {cron: "0 2 * * *", timezone: UTC, paused: true}
tasks:
  - key: load
    file: Users/<you>/etl/orders.py
  - key: report
    file: Users/<you>/etl/report.py
    depends_on: [load]
    retries: 1
```

In the Workspace press **Validate**, then **Sync as job** (API: `POST /api/2.1/jobs/yaml/validate` and `/yaml/sync`). Unknown keys are errors, one YAML file maps to one job, syncing again updates that job,
and a YAML-managed job cannot be edited by hand (edit the file; delete the job to manage it manually). `GET /api/2.1/jobs/{id}/yaml` exports an existing job as YAML. Every run records the YAML
version and the script version (content hash) it used. **Admin > Lineage** shows, per run, the node that ran each task, those versions, and the tables and external databases each task read and wrote.
A task that only reads (or only writes to an external database) leaves no table lineage.

## Connect to other databases

In a notebook choose the connection in a SQL cell's *Run in* list. In a `.py` file: `lb.read_sql("sales_mysql", "SELECT ...")` or `lb.connection("sales_mysql").write(df, "t")`.
Create stored connections in the **Connections** page or with SQL
(`CREATE CONNECTION sales_mysql TYPE mysql OPTIONS (host '...', database '...', user '...', password '...')`).
Passwords are encrypted with the key in `<home>/secret.key` (**back it up**: without it stored passwords are unrecoverable)
and are redacted from query history. Using a connection needs `USE CONNECTION`; creating one needs `CREATE CONNECTION`.

## What works (all covered by tests)

| Area | Status |
|---|---|
| Catalog: catalogs / schemas / managed + external tables / views / volumes | yes |
| Grants (USE CATALOG, USE SCHEMA, SELECT, MODIFY, ...), inheritance, groups, ownership, audit, lineage | yes |
| SQL: SELECT/WITH, CTAS, CREATE TABLE, INSERT, UPDATE, DELETE, MERGE, TRUNCATE, `COPY ... TO` a volume, views, time travel, DESCRIBE/HISTORY, RESTORE, OPTIMIZE, VACUUM, SHOW, USE, GRANT/REVOKE | yes |
| Notebooks: DuckDB and Polars cells that share results, cells on a connection, stop, restart, as job tasks | yes, with a browser test in CI |
| Stored procedures, Spark-only SQL | **no** (clear error) |
| Jobs: graph of notebooks made in the UI, parameters, data checks, repair run, retries, timeouts, cancel, cron + timezone, logs, run-as-owner; queues, workers, recovery from a killed worker | yes |
| UI: Home (recent notebooks, last runs), Workspace, Jobs and runs, Catalog with a lineage graph, Connections, SQL Editor, History, Compute, Admin; light / dark / system theme; menu folds away on a phone | yes |
| Connections to MySQL / SQL Server / PostgreSQL / SQLite (`lb.read_sql`, `lb.connection`, `CREATE CONNECTION`), encrypted secrets | yes. CI runs the demo path (create connection, test, read, land in Delta) against real MySQL, PostgreSQL and SQL Server containers; **partitioned reads, write-back to a source and special-character passwords are verified only against SQLite** |
| Tables, workspace, volumes and run logs on Azure Blob (Azurite) | yes: whole suite passes with `LITEBRICKS_TEST_AZURE=all`; a real storage account, a managed identity and a Codespace are **not yet tested** |
| Docker image (`infrastructure/docker`) and non-prod compose | image built and started with its queue workers in CI, including a killed worker; several workers per queue (`--scale`) **not run on a Docker machine**; prod multi-VM files **not run** |
| Running scripts from a laptop (remote client, P8) | not yet |
| Postgres metastore and worker VMs (P11); Google Sign-In (email sign-in is an unverified demo mode) | not yet: designed in [PLAN.md](PLAN.md) section 8 |
| YAML pipelines (validate, sync, export), Admin > Lineage, email sign-in with unique `thanh_phat`-style storage names | yes: 60 tests (also on blob); the UI was checked by hand in Edge with 18 scripted browser checks against Azurite (not part of CI) |

## Tests

```powershell
.venv\Scripts\python -m pytest -o addopts="" --basetemp=C:\lbtmp   # backend (8 tests need Azurite and skip without it, set LITEBRICKS_TEST_AZURE=1; =all runs everything on blob); short basetemp avoids Windows MAX_PATH errors
cd frontend; npm run typecheck
```

## Security notes

- Catalog privileges are enforced for SQL and the API. A **job or notebook is an OS process** with the server's file access,
  so it is not a sandbox against a malicious script; do not give untrusted users the ability to create jobs on a shared host.
- Non-admins can only read/write `Users/<name>/` in the workspace, and a job may only run files from its owner's folder
  (admins: anywhere), which prevents running someone else's editable code with your privileges.
- DuckDB runs with external file access disabled and configuration locked; `/Volumes/...` paths are checked per volume.
- Tokens are stored hashed. Bind to `127.0.0.1` or put it behind HTTPS (TLS is not built in).
