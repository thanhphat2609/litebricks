# LiteBricks — a lightweight Databricks-style lakehouse

A single-node, one server plus queue workers (several VMs are designed in P11) "Databricks lite": same mental model and UI layout as Databricks
(Catalog Explorer, SQL Editor, Workspace, Jobs, Compute), but the engines are **DuckDB** (SQL, the
role Trino / SQL Warehouse plays) and **Polars** (DataFrames, the role Spark plays). No JVM, no cluster.

## 0. Interpretations I am making (correct me if any is wrong)

| Your words | What I understood | Consequence |
|---|---|---|
| "Polars and DuckDB (Spark and Trino)" | Polars + DuckDB **replace** Spark and Trino | No PySpark API. Scripts use a small `litebricks` SDK returning Polars frames. |
| "Utility Catalog" | **Unity Catalog** | Build our own Unity-Catalog-like metastore (3-level `catalog.schema.table`, grants, lineage, audit). |
| "the one still consider" | Catalog is the open decision | See section 2 for the decision and the alternatives rejected. |
| "building pipeline ... job that can run by choose which python file" | A job = pick `.py` file(s) from the workspace and run them, on demand or on a cron | No Delta Live Tables / declarative pipelines. Optional multi-task DAG is included since it is cheap. |
| "90-100% like Databricks" | Same **UX and concepts**, not same internals | Honest limits are listed in section 7. |

## 1. Architecture

```
 Browser UI (React + TypeScript + Vite SPA)
      │  REST /api/...
 ┌────▼───────────────────────────── litebricks server (FastAPI, 1 process) ─────────────────────┐
 │  Auth (users + PAT)  │  Catalog service  │  SQL service   │  Jobs service  │  Workspace svc  │
 │                      │  (SQLite metastore)│ (DuckDB+sqlglot)│ (runner+cron)  │  (files)        │
 └──────────────────────┴─────────┬──────────┴───────┬────────┴───────┬────────┴─────────────────┘
                                  │                  │                │ subprocess per task
                        <root>/metastore.db     Delta tables      user .py files  ──►  `import litebricks as lb`
                                                (delta-rs)        (Polars / DuckDB via SDK)
```

Data root (default `./lb_data`):
`metastore.db` · `catalogs/<cat>/<schema>/<table>/` (Delta) · `volumes/<cat>/<schema>/<vol>/` ·
`workspace/` (user files) · `runs/<run_id>/<task>.log` · `query_history` (in metastore)

## 2. Key decisions

**Table format = Delta Lake via `deltalake` (delta-rs).** Same format Databricks uses, so tables can be
copied to real Databricks later. Gives ACID, versioning, time travel, `DESCRIBE HISTORY`. Polars
(`write_delta` / `scan_delta`) and DuckDB (via PyArrow dataset) both use it. *Verified by spike.*

**Catalog = our own `LiteCatalog` on SQLite.** Alternatives considered:

| Option | Why not (for "lite") |
|---|---|
| Unity Catalog OSS | Java/JVM service — defeats "light". |
| Iceberg REST (Polaris / Lakekeeper) | Extra service to run; Iceberg write support in Polars/DuckDB still uneven. |
| DuckLake | Young, ties catalog to DuckDB only; Polars can't use it natively. |
| Hive Metastore | Heavy, no 3-level namespace, no grants model. |

SQLite gives zero-ops, transactional metadata. The catalog is behind a service interface so it can be
swapped for Postgres later.

**SQL execution:** parse with `sqlglot` (DuckDB dialect) → collect `catalog.schema.table` references →
check privileges → register each table as a lazy Arrow dataset in a per-query DuckDB connection →
rewrite names → run. Pushdown of filters/projections works through the Arrow dataset. *Verified by spike.*

**UI = Node toolchain, Python runtime.** Node is a *build-time* dependency only; the shipped app is one Python process serving static files.

**Python jobs:** one OS subprocess per task using the server's interpreter, env vars carry run context,
`lb` SDK talks to the catalog in-process-free (opens the same metastore directly).

## 3. Feature map (Databricks → LiteBricks)

| Databricks feature | LiteBricks | Phase |
|---|---|---|
| Unity Catalog: catalogs / schemas / tables | Yes, 3-level namespace, managed + external Delta tables | P1 |
| Volumes | Yes, managed + external directories | P1 |
| Grants / ownership / inheritance | Yes (USE CATALOG, USE SCHEMA, SELECT, MODIFY, CREATE *, READ/WRITE VOLUME, ALL PRIVILEGES) | P1 |
| Lineage, comments, audit log | Table-level lineage (SQL + SDK), comments, audit | P1 |
| SQL editor + query history | DuckDB SQL incl. CTAS / INSERT / DROP / DESCRIBE / SHOW | P2 |
| Time travel, DESCRIBE HISTORY | Via Delta (`VERSION AS OF` through API/SDK, history endpoint) | P2 |
| DataFrame API | Polars through the SDK | P2/P3 |
| Jobs & Workflows | Job → tasks (python file + params + deps), cron, retries, timeout, run history, logs, cancel | P3 |
| REST API | `/api/2.1/unity-catalog/*`, `/api/2.1/jobs/*`, `/api/2.0/sql/*`, `/api/2.0/workspace/*` (shape-inspired, **not** SDK-compatible) | P4 |
| UI: sidebar, Catalog Explorer, SQL Editor, Jobs, Workspace, Compute | Yes | P5 |
| Users / PAT / permissions | Local users + personal access tokens | P6 |
| Notebooks | `.py` notebooks with `# COMMAND ----------` cells (stretch) | P10 (not built) |
| Delta Live Tables, Auto Loader, MLflow, Photon, autoscaling clusters, Genie | **Out of scope** | — |

## 4. Phases and exit criteria

Every phase ends with passing automated tests; I do not move on with a red test.

- **P0 Foundation** — repo layout, `pyproject.toml`, config, venv, test harness. *Exit:* `pytest` runs; `python -m litebricks --help` works.
- **P1 Catalog** — SQLite metastore, catalogs/schemas/tables/volumes, grants + inheritance, lineage, audit. *Exit:* tests for CRUD, name validation, cascade rules, privilege resolution.
- **P2 Engine** — `SqlService` (DuckDB+sqlglot) and `TableService` (Polars/Arrow ↔ Delta), DDL/DML, history. *Exit:* Polars-writes/DuckDB-reads round trip, permission-denied path, time travel, CTAS lineage.
- **P3 Jobs** — job/task/run store, subprocess runner, DAG, retries, timeout, cancel, cron scheduler, `litebricks` SDK. *Exit:* a real `.py` file reads and writes catalog tables as a job; failure/skip/retry/cancel behave.
- **P4 API** — FastAPI routers over P1–P3. *Exit:* API tests via `TestClient`.
- **P5 UI** — React + TypeScript + Vite app in `frontend/` (Node), built into `src/litebricks/ui/static` and served by FastAPI; Monaco bundled from npm (offline-safe). Catalog Explorer, SQL Editor + history, Workspace editor, Jobs + run logs, Compute. *Exit:* `tsc` + `vite build` pass, bundle served by the API and smoke-tested; browser behaviour only claimed if actually exercised.
- **P6 Hardening** — token auth, README. *Exit:* docs match behaviour. (Notebooks and Docker were moved to P9/P10.)

## 5. Repository layout

```
pyproject.toml  PLAN.md  README.md
src/litebricks/
  config.py  __main__.py  errors.py  runtime.py
  sdk.py       (public `litebricks` import for user scripts)
  catalog/     models.py  store.py  service.py  permissions.py
  connections/ client.py  service.py
  engine/      sql.py  tables.py
  jobs/        service.py  (job store, runner, DAG and cron scheduler in one module)
  workspace/   files.py
  api/         app.py  deps.py  routers/uc.py  routers/sql_jobs.py
  ui/static/   (generated by `vite build`, not hand-edited)
frontend/    (Node: React + TS + Vite source; dev server proxies /api to :8000)
tests/
```

## 6. Quality rules

- Identifiers (`catalog`, `schema`, `table`) validated by a strict regex; paths are always built from
  validated identifiers and checked to stay under the data root (no path traversal).
- Workspace file API refuses paths escaping `workspace/`.
- No silent fallbacks: unsupported SQL returns a clear error, not a partial result.
- Each phase's behaviour is covered by tests before it is reported as done.

## 7. Honest limits (read before relying on it)

1. **Single node.** Fine for GB-scale; it will not do what a Spark cluster does at TB scale.
2. **No PySpark API.** `spark.sql(...)`/`spark.table(...)` code must be ported to `lb.sql` / `lb.table` (Polars).
3. **Privileges are enforced on the SQL and API paths.** A Python job is an OS process with the server's file
   permissions and can read Delta files directly. Real isolation needs containers or per-user OS accounts (future work).
4. SQL dialect is **DuckDB's**, not Spark SQL. Most ANSI SQL is identical; Spark-specific functions differ.
5. API shapes mimic Databricks naming but are **not** wire-compatible with `databricks-sdk`.

## 8. Status and roadmap

| Phase | Status |
|---|---|
| P0 Foundation, P1 Catalog, P2 Engine, P3 Jobs, P4 API, P5 UI, P6 Hardening | **Done** |
| **P7 Connections** (Lakehouse-Federation style) | **Done** — 232 backend tests today (156 when P7 closed; 8 need Azurite and skip without it). The 26 real-browser flows (Edge) were run by hand when P7 was built; CI has no browser step. CI also runs the demo path against real MySQL / SQL Server / PostgreSQL containers; partitioned reads, write-back and special-character passwords are verified only against SQLite |
| P8 Remote client | Planned |
| P9 Deployment | Partly done: Dockerfile, non-prod compose, prod master/worker compose files and Caddy exist (non-prod stack runs in CI; the `workers` profile and prod files are only config-validated). Backup/restore tooling, systemd unit and admin-managed libraries: planned |
| P10 Notebooks, MERGE, extras | Planned |
| P11 Scale-out (Postgres metastore, queues, worker VMs, object-storage tables) | Design only, not built |
| P11a Blob workspace, YAML pipelines, run lineage, email sign-in | **Built** in v0.2.0 (see the P11a section for the unverified parts) |

### P7 Connections — as built (copied from Databricks Lakehouse Federation, ConnectorX/Polars, dlt)
- A **connection** is a catalog object (securable `CONNECTION`) with an owner, a comment, non-secret `options`
  (host, port, database, user, driver flags) and an **encrypted** password (Fernet key in `<home>/secret.key`).
- Privileges: `CREATE CONNECTION` (on the metastore) and `USE CONNECTION` (on the connection); `ALL PRIVILEGES` expands.
  Creating `sqlite` connections (arbitrary file path) is admin-only.
- Types: `mysql`, `sqlserver`, `postgres`, `sqlite` (sqlite also lets us test the real read/write path in CI).
- **Reads** use ConnectorX through Polars (`read_database_uri`, optional parallel `partition_on`); **writes / remote DDL** use SQLAlchemy
  (`pymysql`, `pymssql`, `psycopg2`). Results are Polars DataFrames.
- SDK: `lb.connection("name")`, `lb.read_sql("name", "SELECT ...")`, and ad-hoc `lb.mysql_connection(...)`,
  `lb.sqlserver_connection(...)`, `lb.postgres_connection(...)` (credentials passed in code; discouraged).
- SQL: `CREATE CONNECTION ... TYPE mysql OPTIONS (host '...', user '...', password '...')`, `SHOW CONNECTIONS`, `DROP CONNECTION`,
  `GRANT USE CONNECTION ON CONNECTION x TO y`. Passwords are redacted from query history and audit.
- API + UI: `/api/2.1/unity-catalog/connections` (secrets are never returned), Connections page with Test button.
- *Exit (met):* tests for encryption-at-rest, privileges, redaction, URI building with special characters, and a real end-to-end
  read/partitioned read/write/execute against SQLite inside a job subprocess. **MySQL / SQL Server / Postgres are NOT verified against live servers** until someone runs the optional integration test with real credentials.
- Known limits: no foreign catalogs yet (querying remote tables from the SQL editor); no lineage from connections; a malicious job on the same VM can read the encryption key.

**Next up: see [section 9](#9-roadmap-from-here-added-2026-12-22-simple-notebook-first-demo-on-azure), which replaces the earlier order (P8, P9, P11).** Before trusting P7 on production databases, extend the CI check (which covers connect and read only)
to partitioned read, write-back and a special-character password against real MySQL, SQL Server and Postgres, and fix any ConnectorX URI differences it reveals.

### UI polish (done after P7)
Categorised sidebar like Databricks (Workspace / Data / SQL / Data Engineering / Compute / Settings), one SVG icon set instead of emoji,
a Job runs page, and light / dark / match-system themes (persisted; Monaco follows). Measured text contrast is >= 4.5:1 in both themes.
Not done: a custom Monaco theme that matches the panel colours exactly, and keyboard-navigable tree widgets.

### P8 Remote client ("install nothing on the VM side, `pip install litebricks` on a laptop")
`LITEBRICKS_URL` + `LITEBRICKS_TOKEN` switch the SDK to an HTTP client (Arrow transfer for reads/writes), like `databricks-connect`.
Needed before laptop / VS Code development works; today `lb` only works on the VM.

### P9 Deployment
Dockerfile + compose, reverse proxy with HTTPS, systemd unit, admin-managed extra Python libraries (cluster-libraries equivalent), backup/restore of `<home>`.

### P10 Later
Notebooks (Marimo or `# COMMAND ----------` cells), `MERGE INTO`, foreign catalogs via DuckDB `ATTACH`, Postgres metastore, container-isolated jobs.

### P11 Scale-out: queues, worker VMs, load balancer (design; not built)
Goal: one **master** VM (UI, API, scheduler/orchestrator, Postgres) and N **worker** VMs consuming named **queues** (compute pools).
- Prerequisites: Postgres metastore (replaces SQLite), Delta tables + volumes on object storage (Azure Blob in every environment: a real storage account in production, the Azurite emulator locally and in CI; managed tables are already
  supported, see P11a) so any VM can read them, run logs shipped to
  shared storage, the Fernet key distributed to workers, exactly one active scheduler.
- Queue = pool. Admin defines pools; a job/task has a `compute` field (default: owner's pool, then `default`); the master enqueues
  `task_runs(queue, status)` rows; workers claim with `SELECT ... FOR UPDATE SKIP LOCKED`, heartbeat, and expired heartbeats requeue the task.
  Workers dial out to the master's Postgres; no inbound ports on worker VMs. Celery/Redis stays an option behind the same interface.
- API replicas behind a load balancer become possible once state is shared (stateless API; no sticky sessions).
- Sizing: `infrastructure/scripts/gen_queues.py` splits a machine's CPU/RAM by queue weight into hard container limits (disk is advisory).
- Runbook and files: `infrastructure/docs/multi-vm-setup.md`, `infrastructure/prod/multi-vm/`.
- Unchanged limit: a job is still an OS process with the worker's file access; real isolation needs container-per-task.

### P11a Blob workspace, YAML pipelines, run lineage, email sign-in (built, except what is listed under "Not built")
**Built (v0.2.0):**
- **YAML pipelines** (`jobs/pipeline.py`, `JobService.sync_yaml`): a workspace `.yaml` file is the source of truth for one job; strict schema (unknown keys are errors), sync creates or updates the job, a YAML-managed job cannot be edited by hand, `GET /jobs/{id}/yaml` exports a job. Each run stores the YAML version and, per task, the script version (content hash), the host/worker and queue.
- **Run lineage** (Admin > Lineage, `GET /api/2.0/lineage/runs`, admin only): per run and task the node, script and YAML versions, and what was read (tables and `connection:<name>` external databases, now recorded by `lb.read_sql` / `connection().read`) and written. Limits: a task that only reads, or only writes to an external database, leaves no table lineage; "worker" is the container host name until P11 has real queues (set `LITEBRICKS_WORKER_ID` / `LITEBRICKS_QUEUE` to label it).
- **Email sign-in, demo mode** (`LITEBRICKS_AUTH_MODE=email`, `catalog/accounts.py`): `admin@gmail.com` (configurable) is the admin; another Gmail address is asked once for a name that is saved with the email; the storage name is the lower-case underscore form (`Thanh Phat` -> `thanh_phat`: principal, `Users/thanh_phat/`, blob `workspace/Users/thanh_phat/`); names are unique and a clash tells the user to choose another; Gmail dot / `+tag` aliases are one account. **The address is not verified**, so this mode is for private demos only and is off by default (production keeps token sign-in). Real verification (Google Sign-In) is not built. New users have no privileges until an admin grants them.
**Storage slices 1 and 2 (below) are also built.**

**Built (storage slices 1 and 2):** `src/litebricks/storage.py` and `filestore.py`. `LITEBRICKS_STORAGE_URI=az://<container>[/<prefix>]` puts **managed Delta tables** (and external `az://` tables),
**the workspace, volumes and run logs** in Azure Blob; unset keeps local disk. Scripts run from a local scratch copy of their folder, volumes are used through a local mirror
(limit 2000 files / 2 GB; uploaded at process exit), logs are written locally and uploaded when a task attempt ends (so a running task's live log is visible only on its node; periodic upload is not built). Credentials come from `AZURE_STORAGE_*` (connection string, account name + key / SAS, or managed identity); the job runner passes the URI to task subprocesses.
Verified against **Azurite**: write, append, time travel, history, DELETE/CTAS, DuckDB and Polars reads, drop, schema/catalog cleanup, external adopt, 4 concurrent writers, and the whole existing
suite (`LITEBRICKS_TEST_AZURE=all`, also added to CI). Findings: delta-rs needs the emulator flag for Azurite (a plain custom endpoint fails commits with "Invalid table version"); Azurite has no ADLS Gen2, so we use plain Blob.
**Not verified:** a real storage account, managed identity, the docker compose Azurite service (written without Docker available), the CI Azurite steps until they have run.
Also not verified: a Codespace (`.devcontainer/` added), real worker VMs reading each other's blob workspace.
**Not built:** external `az://` volumes; Google Sign-In; per-user defaults for privileges; real worker VMs. MinIO is not used anywhere.
The rest of this section is the design for those.

**Storage.** One blob container `litebricks`. **Every environment uses Azure Blob Storage with the same URI scheme (`az://litebricks/...`)**: local, CI and the demo run the **Azurite** emulator (added to the non-prod compose),
production uses a real storage account (plain Blob, hierarchical namespace off, because Azurite does not emulate ADLS Gen2). Only the endpoint and credentials differ, set by environment
variables (`LITEBRICKS_STORAGE_URI` plus `AZURE_STORAGE_*`, or a managed identity on Azure VMs). A real storage account can also be used for a local demo.
**First task, before building on it: prove that Delta writes (delta-rs) and DuckDB/Arrow reads work against Azurite and a real account** (not yet verified).
```
litebricks/                                container
  workspace/<user>/code/…                  user .py files
  workspace/<user>/jobs/<name>.yaml        pipeline definitions (YAML is the source of truth)
  catalogs/<catalog>/<schema>/<table>/     Delta tables, shared; the owner is metadata and grants, not part of the path
  volumes/<catalog>/<schema>/<volume>/
  runs/<run_id>/<task>.log
```
A user's "database" is a **catalog** (created by the user, named by the user); the UI can list "my databases" by owner. Tables are deliberately not stored under
`workspace/<user>/`, so grants, sharing and ownership transfer do not require moving data.
Concurrent Delta writes: four parallel appenders all committed on Azurite; on a real account this still has to be confirmed.
Workers fetch a task's script from blob into a local scratch directory at run time.

**YAML pipelines.** The file defines the job (tasks, dependencies, compute pool, schedule, parameters), is validated against a schema, and is synced into the `jobs` tables, which become an
index of the YAML. Each run records the blob version of the YAML and of every script it ran.

**Run lineage (Admin tab).** `task_runs` gains `queue`, `worker_id`, `host`; `lineage` gains `run_id`, `task_key`, `script_path`, `script_version`; reads from stored
connections are recorded as lineage sources (today they are not). The Admin view shows job, run, task, worker, script and version, what it read and what it wrote, with a link to the task log.
Until P11 exists, `worker_id` is the host or container name. Queues and per-worker claiming need the P11 Postgres queue.

**Order of work.** Storage interface and YAML jobs first (they produce the versions lineage records), then the lineage columns and Admin tab, then tables on blob.
**Docs to update when built:** README (layout, status table, run instructions), `infrastructure/docs/multi-vm-setup.md`, the prod `.env.example` / compose files, `gen_queues.py`, the non-prod compose (Azurite), `docs/DEMO.md` (lineage step now shows the connection sources).

## 9. Roadmap from here (added 2026-12-22): simple, notebook-first, demo on Azure

This section sets the order of work. Where it differs from sections 4 and 8, this section wins; the older text stays as the design record.
Nothing in this section is built yet, except where it says **exists**.

### Principles

1. **Simple first.** One VM, one compose file, one way to do each thing. A new service or setting needs a reason.
2. **Users write notebooks, not YAML.** SQL cells run on **DuckDB**, Python cells run on **Polars**, and the engine is always shown.
3. **No LiteBricks library in user code.** Python cells are plain `import polars as pl`.
4. **Azure only.** Azurite locally and in CI, a real storage account for the demo.
5. **Every milestone ships with tests in CI.** The Azure demo is the last milestone.

### What we already have, and what is missing

| Area | Exists | Missing |
|---|---|---|
| User workspace | `Users/<name>/` created at sign-in, stored in blob, closed to other non-admins | nothing for code |
| User database | **its own catalog with `raw`, `silver`, `gold` at the first sign-in (M2)**; Share button and `GRANT` | nothing |
| Sign-in | email, unverified demo mode; access tokens | Google Sign-In |
| Jobs | DAG, retries, cron, cancel, logs, **queues and workers (M1)**, **graph editor, parameters, checks, repair run (M4)** | nothing |
| Notebooks | **DuckDB and Polars cells with shared results (M3)** | nothing |
| Loading data | **SQL cells that run on a connection, and `COPY ... TO` a volume (M3)** | nothing |
| CI | backend suite (twice, once on Azurite), UI build, Docker end-to-end demo | nothing |
| CD | none | deploy to the Azure VM, as in `data-platform-dbtcore-ui` |

### Notebook design

A notebook is one text file in the user's workspace, in the `# %%` cell format, so it diffs well in git:

```python
# %% [sql] orders
# SELECT * FROM thanh_phat.silver.orders WHERE status = 'completed'

# %% [python]
import polars as pl
top = orders.group_by("customer_id").agg(pl.col("amount").sum().alias("total"))

# %% [sql]
# CREATE OR REPLACE TABLE thanh_phat.gold.top_customers AS SELECT * FROM top
```

- The UI hides the comment marks: a SQL cell looks like SQL. Each cell has a **DuckDB** or **Polars** badge, also shown on job runs and lineage.
- A named SQL cell gives its result to later Python cells as a Polars LazyFrame. A Polars frame can be queried by name in later SQL cells.
  (Checked with a small script: DuckDB reads registered Polars lazy and eager frames with external access off and the configuration locked.)
- **Tables are read and written only in SQL cells.** Permissions and lineage therefore keep working through the existing SQL engine, and a
  Python cell needs no library, no path and no storage credentials.
- A job is one or more notebooks plus a schedule, set in the UI (see "Notebook jobs" below).
- YAML pipelines and the `litebricks` SDK keep working for existing jobs, but get no new features and leave the main docs and templates.

### Loading data: the user writes it in a notebook

There is no special ingestion command or feature. The user decides what to load, how, and in which format:

```python
# %% [sql shop_mysql] orders
# SELECT * FROM orders WHERE order_ts >= '2026-12-22'

# %% [sql]
# COPY (SELECT *, DATE '2026-12-22' AS ingestion_date FROM orders)
#   TO '/Volumes/thanh_phat/raw/files/orders' (FORMAT parquet, PARTITION_BY (ingestion_date))
```

- The platform supplies two small pieces: a SQL cell can run on a saved **connection** (reusing today's connection code and its
  `USE CONNECTION` check), and `COPY ... TO` can write into a volume the user may write to.
- Parquet with `ingestion_date` is the example we show, not a rule. `CREATE TABLE ... AS SELECT` (Delta) works too.
- Rerun safety is the notebook author's job; the example notebook shows how to replace one day's partition.
- REST APIs: a Python cell can call one with a normal HTTP library. Storing API keys safely comes later.

### Notebook jobs: notebook -> notebook, as in Databricks

```
load_orders ─────┐
                 ├─► clean_orders ─► gold_sales
load_customers ──┘
```

- Each task in a job is one notebook. In the UI the user adds a task, picks a notebook, and picks what it **depends on**. The job page draws the graph.
- Built in M4: the graph editor, a queue per task, parameters, check cells, and "repair run" (run again only the failed and skipped tasks).
- Parameters, including `run_date` (the scheduled day in the job's time zone), are available in every notebook: `:run_date` in SQL and
  `params["run_date"]` in Python (`notebooks/params.py`). A repair uses the parameters of the first try.
- A **check** cell is a query for bad rows; any row fails the task. Results are stored per run (`data_checks`).
- Lineage records the notebook and the cell that wrote a table.
- Notebooks pass data to each other through **tables**, not memory: each task runs in its own process, maybe on another worker.

### Queues on one VM

- Queues: `interactive` (open notebooks), `etl` (default for jobs) and `heavy`. Each task picks its queue in the UI.
- Workers claim tasks from a table, send heartbeats, and only take what fits their CPU and RAM. A dead worker's task is requeued.
- **The queue table lives in the existing SQLite metastore.** On one VM this avoids an extra service. Postgres is needed only when workers run
  on other VMs, so it moves to "Later" together with them.
- How it works (M1): `jobs/queue.py` holds the states and the rules, `jobs/worker.py` runs tasks. A worker holds a *lease* on its task; when its
  heartbeats stop for 30 s, the task is queued again without using up a retry (3 dead workers in a row fail it). A run that is over the job's
  `max_concurrent_runs` waits instead of failing. A scheduled job keeps at most one waiting run.
- Without Docker the server runs tasks itself (`LITEBRICKS_EXECUTION=local`), with the same code. Compose uses `queue` and separate worker containers.
- `interactive` runs open notebooks (M3): one process per notebook and user, in its own container. `notebooks/service.py` keeps the sessions and cells
  in SQLite, `host.py` starts and stops the processes, `kernel.py` is the process, and `runner.py` runs the cells (jobs use the same runner).
- A requeued task can run twice, so writes must be safe to repeat: replace or `MERGE`, not a blind append.

### Milestones

| # | Milestone | Done when |
|---|---|---|
| **M1** (built) | **Queues and workers on one VM.** `litebricks worker`, routing, limits read from settings, waiting runs, requeue | 50 runs submitted at once all finish; killing a worker loses none |
| **M2** (built) | **My workspace, my database.** First sign-in creates the code folder **and** a catalog named after the user, with `raw`, `silver`, `gold`; sharing with `GRANT`; "My data" in the UI | a new user signs in and creates a table with no admin step; a second user cannot see it until it is shared |
| **M3** (built) | **Notebooks.** DuckDB and Polars cells, engine badges, shared results, SQL cells on a connection, `COPY` to a volume, `MERGE` | the demo's load from three databases and raw -> silver -> gold runs in notebooks, with no YAML and no `litebricks` import |
| **M4** (built) | **Notebook jobs.** Notebook -> notebook graph in the UI, schedule, queue per task, parameters, repair run, data checks, lineage per cell | the nightly demo job is created only by clicking in the UI; after one notebook fails, repair reruns only it and what follows |
| **M5** | **Safe for a team.** Google Sign-In (accounts are already Gmail addresses), one container per task, backup and restore | a Python cell cannot read another user's files or any storage key |
| **M6** | **Compute page and tuning.** Queue length, RAM per run, table compaction | results published at 1, 10 and 100 GB |
| **M7** | **Azure demo.** One VM, a real storage account, managed identity, HTTPS | the runbook works on Azure from an empty server, deployed by CD |
| Later | stored API keys, Postgres and worker VMs (P11), laptop client (P8), other clouds | |

Until M5, notebooks run with the server's file access, so only trusted people may use a shared server.

### CI/CD

| When | What runs |
|---|---|
| Every pull request (**exists**) | backend tests, the same suite on Azurite, UI build, Docker end-to-end demo |
| Every pull request (**added in M1**) | lint, 50 runs at once with a worker killed in the middle, and a killed worker container |
| Every pull request (**added in M2**) | browser tests: two users sign in, create a table, share it |
| Every pull request (**added in M3**) | browser test: run a notebook; the demo notebooks run on the three real databases |
| Every pull request (**added in M4**) | browser test: create the demo job by clicking, let one notebook fail, repair the run |
| Started by hand (**added in M1**) | `azure-storage.yml`: storage tests against a **real** Azure account; needs the secret `AZURE_TEST_CONNECTION_STRING`, not run yet |
| Added in M7 | the deploy workflow below |

#### CD: the same way as `data-platform-dbtcore-ui`

Reuse that repository's setup (its ADR 0014, `deploy.yml`, `render_prod_env.py`, `github-secrets.sh`, `vm-setup.sh`, `release.sh`), adapted to one image:

1. CI passes on `main` -> the deploy workflow starts. It can also be run by hand for an older commit on `main`, which is the rollback.
2. It writes the VM's `.env` from **GitHub secrets and variables** and checks it before touching the VM.
3. It connects over SSH with a dedicated key and a pinned host key, and prepares the VM on the first run (Docker, firewall).
4. It copies the sources, builds the image on the VM, starts the stack, and checks `https://<DOMAIN>/api/health`.

Nothing deploys until the variable `PROD_DEPLOY_ENABLED` is `true`. No registry and no Azure login are needed in GitHub.

| Name | Kind | Value |
|---|---|---|
| `PROD_VM_HOST`, `PROD_SSH_USER`, `PROD_SSH_PRIVATE_KEY`, `PROD_SSH_KNOWN_HOSTS` | secret | how GitHub reaches the VM |
| `LITEBRICKS_SECRET_KEY` | secret | encrypts saved connection passwords; generated once, **back it up** |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | secret | Google Sign-In (M5) |
| `DOMAIN`, `ACME_EMAIL` | variable | public address and HTTPS certificate |
| `LITEBRICKS_STORAGE_URI`, `AZURE_STORAGE_ACCOUNT_NAME` | variable | where the data lives; the VM's managed identity gives access, so there is no storage key |
| `PROD_SSH_PORT` | variable | only if SSH is not on 22 |
| `PROD_DEPLOY_ENABLED` | variable | the on/off switch |

`infrastructure/prod/scripts/github-placeholders.sh` creates all of these with placeholder values and deploys switched off.

To build in LiteBricks: a **single-VM** production compose file (only the multi-VM files exist), reading the secret key from the environment
(today it is a file, `<home>/secret.key`), and a backup of the data volume before each release, because the SQLite metastore lives there.
A deploy restarts the workers: a running task is requeued (M1), so deploy at a quiet time.
