# Settings

LiteBricks reads environment variables. In Docker they are in the `.env` file next to the compose file; `.env.example` explains each one.

## Storage

Set `LITEBRICKS_STORAGE_URI=az://<container>[/<prefix>]` and **everything durable** is in Azure Blob: tables, the workspace, volumes and run logs. Without it, all of that is on local disk under `<home>`.

| Where | Credentials |
|---|---|
| Docker non-prod | the **Azurite** emulator; the values are already in `.env.example` |
| On your computer | `AZURE_STORAGE_CONNECTION_STRING=UseDevelopmentStorage=true` with Azurite running |
| A real storage account (plain Blob, hierarchical namespace off) | `AZURE_STORAGE_CONNECTION_STRING`; or `AZURE_STORAGE_ACCOUNT_NAME` with `AZURE_STORAGE_ACCOUNT_KEY` or `AZURE_STORAGE_SAS_TOKEN`; or only the name, to use the VM's managed identity |

The whole backend suite passes on Azurite. The demo ran on a real account with an account key. **A managed identity is not tested yet, and the suite has not run on a real account.** Limits: a volume is mirrored to the server when used, at most 2000 files or 2 GB;
the log of a task is uploaded when the task ends (with Postgres every few seconds); external volumes must be local folders.

## Limits and queues

| Variable | Default | Meaning |
|---|---|---|
| `LITEBRICKS_QUEUES` | `etl,heavy` | the allowed queues; the first is the default |
| `LITEBRICKS_EXECUTION` | `local` | `queue`: only separate workers run tasks (`litebricks worker --queue etl --concurrency 2`) |
| `LITEBRICKS_MAX_PARALLEL_TASKS` | `4` | tasks at once inside `litebricks serve` |
| `LITEBRICKS_DUCKDB_MEMORY_LIMIT`, `LITEBRICKS_DUCKDB_THREADS` | `2GB`, `4` | per query and per task; the thread limit also applies to Polars |
| `LITEBRICKS_COMPACT_FILES` | `50` | join the small files of a table after a write that leaves this many too many; `0` = never |
| `LITEBRICKS_MAX_NOTEBOOKS` | `8` | notebooks open at once inside `litebricks serve` (a separate worker uses its `--concurrency`) |
| `LITEBRICKS_NOTEBOOK_IDLE_MINUTES` | `30` | close a notebook that is not used for this long |
| `LITEBRICKS_LEASE_SECONDS` | `30` | a worker silent for this long is treated as dead |

### How much memory

- A task can use **more than** `LITEBRICKS_DUCKDB_MEMORY_LIMIT`: that is for DuckDB's own data, and reading and writing files comes on top. With a limit of 2 GB the most we measured was 3.5 GB.
- What does not fit goes to disk, in `<home>/spill`. That is slower. One query takes at most 70 % of the free disk space, so it cannot fill the disk; if that is not enough, it stops with an error.
- **Compute** shows what each task really used. Start with the defaults, look there after a week, then change. [Benchmark](benchmark.md) has numbers for 1, 10 and 100 GB.

## Python cells

| Variable | Default | Meaning |
|---|---|---|
| `LITEBRICKS_SANDBOX` | `process` | `docker`: each open notebook and running task gets a container; the Docker stacks set this. `process` is for one person |
| `LITEBRICKS_SANDBOX_MEMORY`, `LITEBRICKS_SANDBOX_CPUS` | `2g`, `2` | per container; in the Docker stacks `LB_PYTHON_MEM` and `LB_PYTHON_CPUS` |
| `LITEBRICKS_SANDBOX_NETWORK` | `litebricks-sandbox` | made by the worker when missing; `none` = no internet for notebooks |
| `LITEBRICKS_SANDBOX_IMAGE` | `litebricks:local` | an image with Python, Polars and LiteBricks; add your own libraries to it |
| `DOCKER_GID` | `0` | Docker stacks only: the group that owns `/var/run/docker.sock`. `make up` finds it |

This memory comes on top of the memory of the workers: plan `LB_PYTHON_MEM` times the notebooks and tasks at once.

## Sign-in and data folder

| Variable | Meaning |
|---|---|
| `LITEBRICKS_AUTH_MODE` | `google`, `email` for the private demo, or `token` (default) |
| `LITEBRICKS_ADMIN_EMAIL`, `LITEBRICKS_ALLOWED_EMAIL_DOMAINS`, `LITEBRICKS_ALLOWED_EMAILS` | who becomes admin, and who may sign in |
| `LITEBRICKS_PUBLIC_URL`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | for Google, see [Sign-in](sign-in.md); alerts also use the public URL for their link |
| `LITEBRICKS_HOME` (or `--home`) | the data folder, `./lb_data` by default |

## Several VMs

The compose files of [Many VMs](../infrastructure/multi-vm.md) set these.

| Variable | Meaning |
|---|---|
| `LITEBRICKS_METASTORE_URL` | `postgresql://user:password@host:5432/database?sslmode=require`: catalog and queue in Postgres, the same on every VM. Empty = SQLite in the data folder. Needs `LITEBRICKS_STORAGE_URI` when there is more than one VM |
| `LITEBRICKS_SECRET_KEY_FILE` | the key for saved passwords, the same on every VM. Empty = `<home>/secret.key`, made when needed |
| `LITEBRICKS_VM` | the name of the machine on the Compute page; the host name by default |

`litebricks serve --no-auth` switches sign-in off. It is refused unless the server listens only on this computer.
