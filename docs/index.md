# LiteBricks

A small, Databricks-like data platform on one server. SQL runs on **DuckDB**, Python runs on **Polars**, and tables are **Delta Lake** on Azure Blob Storage or local disk.

**Status:** milestones 1 to 7 are done and tested. The demo ran on real Azure on 2026-12-25 ([video](https://youtu.be/lJ3ovZXYmvU)). Managed identity and a real Google client are **not** tried yet. See the [roadmap](roadmap.md).

## What it does

| Area | What you get |
|---|---|
| Notebooks | SQL cells on DuckDB and Python cells on Polars that share results by name; the engine is always shown |
| Jobs | Notebook → notebook graphs made in the UI, schedules, parameters, data checks, repair run |
| Catalog | Your own database at the first sign-in, sharing, permissions, volumes, history, lineage as a graph |
| Connections | Read from MySQL, PostgreSQL, SQL Server and SQLite; passwords are encrypted |
| Compute | Queues with their own workers, CPU and RAM, on one VM or [several](infrastructure/multi-vm.md); a dead worker's tasks run again; waiting time and memory per task; which worker took which task |

## I want to…

| | Read |
|---|---|
| See it working | [Video](https://youtu.be/lJ3ovZXYmvU) (6:41), or do it yourself: [Prepare the demo](getting-started/demo-setup.md), then the [demo](getting-started/demo.md) of every feature |
| Change the code | [Development](getting-started/development.md), then the [codemap](architecture/codemap.md) |
| Write notebooks | [Notebooks](guide/notebooks.md) |
| Ask a quick question in SQL | [SQL editor](guide/sql-editor.md) |
| Schedule notebooks | [Jobs](guide/jobs.md) |
| Share data, connect a database | [Data and access](guide/data-and-access.md) |
| Set limits and storage | [Settings](operations/settings.md) |
| Know how fast it is, and how much memory it needs | [Benchmark](operations/benchmark.md) |
| Create the VMs and the storage in Azure | [Azure resources](infrastructure/azure.md) |
| Deploy from GitHub | [Deploy](infrastructure/deploy.md) |
| Run jobs on other machines | [Many VMs](infrastructure/multi-vm.md) |
| Let people sign in with Google | [Sign-in](operations/sign-in.md) |
| Know what is ready for production | [Production](operations/production.md) |
| Understand how it fits together | [Architecture overview](architecture/overview.md) |
| Change the look | [Design system](design/design-system.md) |
| Know why we chose X | [Decisions](adr/README.md) |
