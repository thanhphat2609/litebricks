# LiteBricks

A small, Databricks-like data platform on one server. SQL runs on **DuckDB**, Python runs on **Polars**, and tables are **Delta Lake** on Azure Blob Storage or local disk. No Spark, no cluster, no YAML: users write notebooks.

> **Status: milestones 1 to 7 are done.** Notebooks with SQL and Python cells, jobs as graphs of notebooks, queues with workers, a database and code folder for every user, sharing, connections to MySQL, PostgreSQL and SQL Server, lineage, Google Sign-In, Python in containers of its own, backup, waiting time and memory of every task, and automatic compaction are tested in CI. The demo of milestone 8 ran on three real Azure VMs and a real storage account on 2026-12-25 ([video](#demo-video)). **Not tried yet:** managed identity, the file that creates the Azure resources, and a sign-in with a real Google client. See the [roadmap](docs/roadmap.md).

## Demo Video

[![LiteBricks on three Azure VMs: demo on YouTube](https://img.youtube.com/vi/lJ3ovZXYmvU/0.jpg)](https://youtu.be/lJ3ovZXYmvU)

The demo (6:41, captions, no voice) runs on real Azure: a master VM, two worker VMs and Azure Blob Storage, deployed from GitHub Actions. It loads data from MySQL, PostgreSQL and SQL Server and builds gold tables from it (raw → silver → gold):

| Time | Part |
|---|---|
| [0:16](https://youtu.be/lJ3ovZXYmvU?t=16) | People and connections |
| [0:42](https://youtu.be/lJ3ovZXYmvU?t=42) | Notebooks: SQL on DuckDB, Python on Polars |
| [1:20](https://youtu.be/lJ3ovZXYmvU?t=80) | A nightly job that fails, and its repair |
| [3:10](https://youtu.be/lJ3ovZXYmvU?t=190) | Questions in SQL, restore after a mistake, lineage |
| [4:18](https://youtu.be/lJ3ovZXYmvU?t=258) | Share only the gold data with a group |
| [4:51](https://youtu.be/lJ3ovZXYmvU?t=291) | A worker is killed, the other one finishes the task |
| [5:58](https://youtu.be/lJ3ovZXYmvU?t=358) | For the admin: run lineage, clean-up, audit log |
| [6:24](https://youtu.be/lJ3ovZXYmvU?t=384) | The Delta tables in the storage account |

Waiting parts play at 4x speed and are marked. The data is made up. The Azure resources were deleted after the demo, so there is no live site. To do it yourself, follow the [demo guide](docs/getting-started/demo.md).

## Screenshots

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/ui-home-dark.png">
  <img alt="Home: start something new, recent notebooks and the last job runs" src="docs/images/ui-home.png">
</picture>

![A notebook with SQL and Python cells, each showing its engine](docs/images/ui-notebook.png)

![A job run: the graph of notebooks and the log](docs/images/ui-run.png)

![Compute: queues, memory and workers](docs/images/ui-compute.png)

## Try it

You need Docker.

```bash
make up
```

Open http://127.0.0.1:8000 and sign in with any Gmail address (the demo does not check it). Then [prepare the demo](docs/getting-started/demo-setup.md): it starts three example databases and shows every feature.
Without `make` (Windows): copy `.env.example` to `.env` in `infrastructure/non-prod` and run `docker compose up -d --build` there.

## How it fits together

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

More in the [architecture overview](docs/architecture/overview.md).

## Where things are

| Folder | What it is |
|---|---|
| [`apps/api`](apps/api) | server, workers and engine (Python package `litebricks`) and tests |
| [`apps/web`](apps/web) | web app (React + TypeScript) and browser tests |
| [`docs`](docs/index.md) | all documentation |
| [`infrastructure`](infrastructure/README.md) | Docker image, non-prod and prod files |
| [`scripts`](scripts) | the structure check that CI runs, and the benchmark |

Every file is listed in the [codemap](docs/architecture/codemap.md).

## Read next

| I want to… | |
|---|---|
| Use it | [Notebooks](docs/guide/notebooks.md), [SQL editor](docs/guide/sql-editor.md), [Jobs](docs/guide/jobs.md), [Data and access](docs/guide/data-and-access.md) |
| Change it | [Development](docs/getting-started/development.md), [Design system](docs/design/design-system.md), [Decisions](docs/adr/README.md) |
| Run it | [Settings](docs/operations/settings.md), [Infrastructure](docs/infrastructure/overview.md), [Production](docs/operations/production.md), [Benchmark](docs/operations/benchmark.md) |

## Security in short

Permissions are checked for SQL and the API. Python cells run in containers of their own that hold no key and no files of other people, when `LITEBRICKS_SANDBOX=docker` is set (it is, in the Docker stacks). The demo's email sign-in does not check the address; [Google Sign-In](docs/operations/sign-in.md) does. Details: [Production](docs/operations/production.md).
