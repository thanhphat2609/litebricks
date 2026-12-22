# Roadmap

Simple, notebook-first, on Azure. Milestones 1 to 6 are done. The [first plan](research/first-plan.md) is kept as history.

## Principles

1. **Simple first.** One VM and one compose file are enough to start; more VMs are a choice. One way to do each thing. A new service or setting needs a reason.
2. **Users write notebooks, not YAML.** SQL cells run on **DuckDB**, Python cells run on **Polars**, and the engine is always shown.
3. **No LiteBricks library in user code.** Python cells are plain `import polars as pl`.
4. **Azure only.** Azurite locally and in CI, a real storage account for the demo.
5. **Every milestone ships with tests in CI.** The Azure demo is the last milestone.

## Milestones

| # | Milestone | Done when |
|---|---|---|
| **M1** (done) | **Queues and workers on one VM.** Routing, limits, waiting runs, requeue | 50 runs submitted at once all finish; killing a worker loses none |
| **M2** (done) | **My workspace, my database.** First sign-in creates the code folder and a database named after the user; sharing | a new user creates a table with no admin step; a second user cannot see it until it is shared |
| **M3** (done) | **Notebooks.** DuckDB and Polars cells, shared results, cells on a connection, `COPY` to a volume, `MERGE` | the demo runs in notebooks, with no YAML and no `litebricks` import |
| **M4** (done) | **Notebook jobs.** Graph made in the UI, schedule, queue per task, parameters, data checks, repair run, lineage per cell | the nightly demo job is made only by clicking; repair reruns only the failed notebook and what follows |
| UI round (done) | Home page, one menu item for jobs and runs, times in words, lineage graph, small first load, phone menu | browser tests in CI |
| Structure (done) | `apps/api`, `apps/web`, small files, this docs folder, a structure check in CI | `make lint` passes |
| **M5** (done) | **Safe for a team.** Google Sign-In, one container per notebook and task for Python, backup and restore | a Python cell cannot read another user's files or any storage key |
| **M6** (done) | **Compute page and tuning.** Queue length and waiting time, memory per task, tables written as a stream, automatic compaction | [results published](operations/benchmark.md) at 1, 10 and 100 GB |
| **M7** (next) | **Worker VMs.** Web, API and Postgres on a master VM; jobs on worker VMs that ask the master for work. One VM with SQLite still works | in CI, a master and two workers that share only Postgres and the storage; one worker is stopped during a job, and the job still finishes |
| **M8** | **Azure demo.** A master VM and a worker VM, a real storage account, managed identity, HTTPS, deployed by CD | the runbook works on Azure from an empty server |
| Later | stored API keys, a laptop client, other clouds | |

### Milestone 7 in parts

| Part | What |
|---|---|
| Postgres | catalog and queue in Postgres when `LITEBRICKS_METASTORE_URL` is set, otherwise SQLite as today |
| Master VM | web, API, scheduler, SQL editor and open notebooks, Postgres, HTTPS |
| Worker VM | jobs only, with Python cells in containers. It opens no port: it asks the master for tasks |
| Compute page | which VM each worker is on |
| Backup | works with Postgres too |

It does not make one query faster: a task still runs on one VM. It lets more tasks run at once, and keeps heavy jobs away from the web app. Design: [multi-VM](infrastructure/multi-vm.md).

## What CI runs

| When | What |
|---|---|
| Every pull request | structure check, ruff, prettier; backend tests on local disk and again on Azurite; UI build; browser tests; the Docker demo with three real databases and a killed worker; a notebook that tries to reach keys, files and the storage; backup and restore |
| By hand | `azure-storage.yml`: storage tests on a **real** Azure account. Needs the secret `AZURE_TEST_CONNECTION_STRING`; **not run yet** |
| With M8 | the deploy workflow, see [decision 0005](adr/0005-deploy-over-ssh-from-github-actions.md) |
