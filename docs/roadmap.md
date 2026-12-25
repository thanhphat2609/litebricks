# Roadmap

Simple, notebook-first, on Azure. Milestones 1 to 7 are done. The [first plan](research/first-plan.md) is kept as history.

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
| **M7** (done) | **[Worker VMs](infrastructure/multi-vm.md).** Web, API and Postgres on a master VM; jobs on worker VMs that ask the master for work. One VM with SQLite still works | in CI, a master and two workers that share only Postgres and the storage; one worker is stopped during a job, and the job still finishes |
| Writing code (done) | Notebooks save by themselves, undo, Shift+Enter, suggestions for tables and columns, the wrong line in red; the SQL editor has tabs, Stop and a result for each statement; cells, keys and results work like in Databricks; everything that deletes asks first | browser tests in CI |
| Upkeep (done) | A failed run is shown to its owner and can go to Teams, Slack or Discord; old runs, queries and files are found every day and [deleted only after an admin says yes](operations/production.md#clean-up-old-things) | backend and browser tests in CI; **not sent to a real channel yet** |
| Groups (done) | An admin adds people to a group and takes them out in the web app; what is shared with the group follows | browser test in CI |
| Routing (done) | Admins see how tasks find a worker: now, per machine, and in one run, also when a task moves to another VM ([Jobs](guide/jobs.md#which-worker-took-which-task)) | in CI, a VM is killed and the page shows both VMs |
| **M8** (demo done, two parts open) | **Azure demo.** [Deploy from GitHub](infrastructure/deploy.md) and the [file for the Azure resources](infrastructure/azure.md) are built. On 2026-12-25 the demo ran on a master VM and two worker VMs with a real storage account and HTTPS, deployed by CD ([video](https://youtu.be/lJ3ovZXYmvU)). **Open:** managed identity (the demo used an account key), and the file for the resources (the VMs were made by hand) | the runbook works on Azure from an empty server |
| Later | stored API keys, a laptop client, other clouds | |

## What CI runs

| When | What |
|---|---|
| Every pull request | structure check, ruff, prettier; backend tests on local disk, on Azurite, and with the catalog in Postgres; a master and two workers, one of which is killed during a job; the deploy script over SSH, twice, against the CI machine, and the demo on it; UI build; browser tests; the Docker demo of the features with three real databases, and a killed worker; a notebook that tries to reach keys, files and the storage; backup and restore |
| By hand | `azure-storage.yml`: storage tests on a **real** Azure account. Needs the secret `AZURE_TEST_CONNECTION_STRING`; **not run yet** |
| After CI on `main` | the deploy, when `PROD_DEPLOY_ENABLED` is `true`; run on Azure once, started by hand, on 2026-12-25 |
