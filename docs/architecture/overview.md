# Architecture overview

This is **one VM**: one server, and one worker container per queue. The workers can also be on [other VMs](../infrastructure/multi-vm.md).

```mermaid
flowchart LR
  user([Browser]) --> api[LiteBricks server<br/>pages, API, scheduler]
  api --> meta[(Metastore: SQLite or Postgres<br/>catalog, jobs, task queue)]
  etl[Worker: etl] --> meta
  heavy[Worker: heavy] --> meta
  nb[Worker: interactive<br/>open notebooks] --> meta
  api --> engine{{SQL engine<br/>DuckDB, Delta}}
  etl --> engine
  heavy --> engine
  nb --> engine
  etl <-->|pipe| py[Python cells<br/>one container each,<br/>no keys]
  heavy <-->|pipe| py
  nb <-->|pipe| py
  engine --> blob[(Azure Blob or local disk<br/>Delta tables, volumes,<br/>notebooks, logs)]
  src[(MySQL, PostgreSQL,<br/>SQL Server)] -->|connections| engine
```

| Part | Technology | Role |
|---|---|---|
| Web app | React, TypeScript, Vite, Monaco | all pages; Node is only needed to build it |
| API | FastAPI | `/api/2.1/unity-catalog/*`, `/api/2.1/jobs/*`, `/api/2.0/sql/*`, `/api/2.0/notebooks/*`, `/api/2.0/workspace/*`, `/api/health` |
| Catalog | SQLite (`metastore.db`), or Postgres for several VMs | names, permissions, lineage, audit, connections |
| SQL engine | sqlglot + DuckDB | checks permissions, then reads Delta tables lazily |
| Python cells | Polars, in a container per notebook or task | gets frames and gives frames back over a pipe; has no key ([decision 0007](../adr/0007-python-cells-in-containers.md)) |
| Storage | Delta Lake on Azure Blob or local disk | tables with history; volumes for files |
| Jobs | queue in the metastore, workers as processes | graphs, retries, limits, cancel, runs as the owner |

## How a SQL statement runs

1. The text is split into statements. Databricks-style commands (`SHOW`, `GRANT`, `USE`) are handled directly.
2. sqlglot parses the rest. Kinds of statements we do not know are refused.
3. Names become `catalog.schema.table`; permissions are checked; views are opened with their owner's rights.
4. DuckDB runs the query in a new, locked connection that can only read what step 3 allowed.
5. Writes go through delta-rs batch by batch, so a result can be larger than the memory. When a table has too many small files, they are joined ([decision 0008](../adr/0008-writes-as-a-stream-and-compaction.md)). What was read and written is saved as lineage.

## How a job runs

1. **Run now** or the scheduler adds a run and its tasks to the queue.
2. A worker of the right queue claims a task that has nothing left to wait for, and keeps it alive with a heartbeat.
3. The notebook runs in its own process. The first Python cell starts a container for the Python code. Cell results, checks and the log are saved.
4. When a worker stops answering for 30 seconds, the task goes back to the queue. See [decision 0003](../adr/0003-task-queue-in-sqlite.md).

An open notebook works the same way, on the queue `interactive`, but its process stays alive between cells.

## Where data is

| | With Azure Blob | Without |
|---|---|---|
| Tables `catalogs/<catalog>/<schema>/<table>/`, `volumes/`, `workspace/`, `runs/` | in the container | under `<home>` (`./lb_data`) |
| `metastore.db`, `secret.key`, `admin_token`, temporary copies, `spill/` (what does not fit in a query's memory) | under `<home>` | under `<home>` |

## Limits

1. **A query runs on one machine.** Good for gigabytes, not for what a Spark cluster does with terabytes. The [benchmark](../operations/benchmark.md) shows 1, 10 and 100 GB.
2. **Python is kept apart only with `LITEBRICKS_SANDBOX=docker`.** With `process`, a cell can read the server's files. A container shares the kernel with the VM, so it is a good wall, not a perfect one.
3. **SQL is DuckDB's**, not Spark's. There is no PySpark.
4. The API looks like Databricks' but does not work with the `databricks-sdk`.

## Many VMs

Jobs can run on other machines. Then the metastore is in **Postgres** on the master VM, and worker VMs ask it for tasks; all files are in Azure Blob. The code is the same. See [Many VMs](../infrastructure/multi-vm.md) and [decision 0009](../adr/0009-postgres-for-several-vms.md).
