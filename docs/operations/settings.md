# Settings

LiteBricks reads environment variables. In Docker they are in the `.env` file next to the compose file; `.env.example` explains each one.

## Storage

Set `LITEBRICKS_STORAGE_URI=az://<container>[/<prefix>]` and **everything durable** is in Azure Blob: tables, the workspace, volumes and run logs. Without it, all of that is on local disk under `<home>`.

| Where | Credentials |
|---|---|
| Docker non-prod | the **Azurite** emulator; the values are already in `.env.example` |
| On your computer | `AZURE_STORAGE_CONNECTION_STRING=UseDevelopmentStorage=true` with Azurite running |
| A real storage account (plain Blob, hierarchical namespace off) | `AZURE_STORAGE_CONNECTION_STRING`; or `AZURE_STORAGE_ACCOUNT_NAME` with `AZURE_STORAGE_ACCOUNT_KEY` or `AZURE_STORAGE_SAS_TOKEN`; or only the name, to use the VM's managed identity |

The whole backend suite passes on Azurite. **A real account and a managed identity are not tested yet.** Limits: a volume is mirrored to the server when used, at most 2000 files or 2 GB;
the live log of a running task is on the worker that runs it, and is uploaded when the task ends; external volumes must be local folders.

## Limits and queues

| Variable | Default | Meaning |
|---|---|---|
| `LITEBRICKS_QUEUES` | `etl,heavy` | the allowed queues; the first is the default |
| `LITEBRICKS_EXECUTION` | `local` | `queue`: only separate workers run tasks (`litebricks worker --queue etl --concurrency 2`) |
| `LITEBRICKS_MAX_PARALLEL_TASKS` | `4` | tasks at once inside `litebricks serve` |
| `LITEBRICKS_DUCKDB_MEMORY_LIMIT`, `LITEBRICKS_DUCKDB_THREADS` | `2GB`, `4` | per query and per task; the thread limit also applies to Polars |
| `LITEBRICKS_MAX_NOTEBOOKS` | `8` | notebooks open at once inside `litebricks serve` (a separate worker uses its `--concurrency`) |
| `LITEBRICKS_NOTEBOOK_IDLE_MINUTES` | `30` | close a notebook that is not used for this long |
| `LITEBRICKS_LEASE_SECONDS` | `30` | a worker silent for this long is treated as dead |

## Sign-in and data folder

| Variable | Meaning |
|---|---|
| `LITEBRICKS_AUTH_MODE` | `email` for the private demo; leave it out for access tokens |
| `LITEBRICKS_ADMIN_EMAIL`, `LITEBRICKS_ALLOWED_EMAIL_DOMAINS` | who becomes admin, and who may sign in, in email mode |
| `LITEBRICKS_HOME` (or `--home`) | the data folder, `./lb_data` by default |

`litebricks serve --no-auth` switches sign-in off. It is refused unless the server listens only on this computer.
