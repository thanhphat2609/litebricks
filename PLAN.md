# LiteBricks — a lightweight Databricks-style lakehouse

A single-node, single-process "Databricks lite": same mental model and UI layout as Databricks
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
| Notebooks | `.py` notebooks with `# COMMAND ----------` cells (stretch) | P6 |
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
  config.py  __main__.py
  catalog/   models.py  store.py  service.py  permissions.py
  engine/    sql.py  tables.py
  jobs/      store.py  runner.py  scheduler.py
  workspace/ files.py
  api/       app.py  routers/*.py
  sdk/       (public `litebricks` import for user scripts)
  ui/static/ (generated by `vite build`, not hand-edited)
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
| **P7 Connections** (Lakehouse-Federation style) | **Done** — 154 backend tests + 26 real-browser flows (Edge) pass. MySQL / SQL Server / Postgres paths are **not verified against live servers** (only SQLite is end-to-end) |
| P8 Remote client | Planned |
| P9 Deployment | Planned |
| P10 Notebooks, MERGE, extras | Planned |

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

**Next up: P8 (remote client), then P9 (deployment).** Before trusting P7 on production databases, run a one-off check against a real
MySQL, SQL Server and Postgres (connect, read, partitioned read, write, special-character password) and fix any ConnectorX URI differences it reveals.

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
- Prerequisites: Postgres metastore (replaces SQLite), Delta tables + volumes on object storage (S3/MinIO) so any VM can read them, run logs shipped to
  shared storage, the Fernet key distributed to workers, exactly one active scheduler.
- Queue = pool. Admin defines pools; a job/task has a `compute` field (default: owner's pool, then `default`); the master enqueues
  `task_runs(queue, status)` rows; workers claim with `SELECT ... FOR UPDATE SKIP LOCKED`, heartbeat, and expired heartbeats requeue the task.
  Workers dial out to the master's Postgres; no inbound ports on worker VMs. Celery/Redis stays an option behind the same interface.
- API replicas behind a load balancer become possible once state is shared (stateless API; no sticky sessions).
- Sizing: `infrastructure/scripts/gen_queues.py` splits a machine's CPU/RAM by queue weight into hard container limits (disk is advisory).
- Runbook and files: `infrastructure/docs/multi-vm-setup.md`, `infrastructure/prod/multi-vm/`.
- Unchanged limit: a job is still an OS process with the worker's file access; real isolation needs container-per-task.
