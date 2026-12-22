# Multi-VM setup: one master, many worker VMs

> **Status: design + deployment files only, being built as [milestone 7](../roadmap.md).** The pieces this relies on (Postgres metastore, queue table, `litebricks worker`,
> object-storage tables) are the planned **P11** work in the [first plan](../research/first-plan.md). Queues and `litebricks worker` exist for **one VM** (SQLite); several VMs still need Postgres. Nothing here has been run.

**Storage ([first plan](../research/first-plan.md), P11a):** object storage is **Azure Blob Storage** everywhere: a real storage account here, the Azurite emulator in non-prod (same `az://` URIs and `AZURE_STORAGE_*` variables). Managed Delta tables on blob already work in the code; the prod files below use these variables but have not been run.

![architecture](../architecture/architecture.svg)

## Roles

| VM | Runs | Public? |
|---|---|---|
| **Master** | Caddy (HTTPS) → LiteBricks API + UI + scheduler/orchestrator, Postgres (metastore + queue table) | 443 only |
| **Worker** (1..N) | One container per queue (`litebricks worker --queue X`), sized by `gen_queues.py` | none |
| **Object storage** | Azure Blob container (plain Blob, hierarchical namespace off) holding the Delta tables; volumes and run logs move there later | no (managed identity / keys) |

```
users ──443──► MASTER VM ──────────────────────────────┐
               Caddy → API/UI/scheduler                │  enqueue run → task_runs(queue='heavy', status=PENDING)
               Postgres :5432 (private IP only) ◄──────┼──────────────────────────────┐
                                                       │                              │ claim / heartbeat / finish
        WORKER VM-A: etl ×3, heavy ×1  ────────────┤  (workers dial OUT to master; │ (SELECT … FOR UPDATE SKIP LOCKED)
        WORKER VM-B: heavy ×1              ────────────┘   master never dials workers) │
                          └── all read/write Delta tables in Azure Blob ◄──────────────────────┘
```

Workers **connect to the master**, not the other way round, so worker VMs need no inbound ports and can be added or removed freely.

## How a run reaches a worker

1. A user submits a job run. Each task has a `compute` pool (set in the UI or the job JSON); empty means the owner's default pool, then `etl`.
2. The master resolves the pool to a **queue name** and inserts a `PENDING` row per ready task (the DAG is still ordered by the master).
3. Every worker polls only the queues it was started with. It claims a row atomically (`FOR UPDATE SKIP LOCKED`), marks it `RUNNING`, spawns the
   task subprocess and heartbeats every few seconds.
4. When the task ends, the worker writes status, exit code and the log (to object storage), and the master schedules downstream tasks.
5. If a worker dies, its heartbeat expires and the master requeues the task (subject to the task's retry policy). Cancel sets a flag the worker sees on its next heartbeat.
6. If no worker listens on a queue, tasks stay `PENDING` and the UI shows "waiting for compute".

More throughput on a queue = start another worker on that queue, on any VM. Queue = pool of identical capacity; use separate queues for different sizes or teams.

## 1. Prepare the network

| From → To | Port | Why |
|---|---|---|
| Internet → master | 443 (80 for ACME) | UI/API through Caddy |
| Worker VMs → master private IP | 5432 | Postgres (queue + catalog) |
| Worker VMs → object storage | 443 | Delta data |
| Master/workers → external databases | as needed | connections (MySQL, SQL Server, …) |

Put master and workers in one private subnet / VPC (or WireGuard). **Do not publish 5432 on a public interface**; the master compose binds it to `LB_PRIVATE_IP`
and you should also restrict it with a security group / `ufw allow from <worker-subnet> to any port 5432`. Require TLS (`sslmode=require`).

## 2. Master VM

```bash
git clone … && cd litebricks/infrastructure/prod/multi-vm/master
cp .env.example .env            # LB_IMAGE, LB_DOMAIN, ACME_EMAIL, LB_PRIVATE_IP, POSTGRES_PASSWORD, LITEBRICKS_STORAGE_URI
docker compose up -d
docker compose exec litebricks cat /data/admin_token     # first sign-in
```

Create the limited worker role (workers must not be Postgres superusers):

```sql
CREATE ROLE lb_worker LOGIN PASSWORD '…';
GRANT CONNECT ON DATABASE litebricks TO lb_worker;
GRANT USAGE ON SCHEMA public TO lb_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO lb_worker;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO lb_worker;
```

Back up on the master: the Postgres volume and **`secret.key`** (in `lb_data`); without the key, stored connection passwords are unrecoverable.

## 3. Each worker VM

Install Docker, then copy `secret.key` from the master to `/etc/litebricks/secret.key` (`chmod 600`, root-owned) and:

```bash
cd litebricks/infrastructure/prod/multi-vm/worker
cp .env.example .env            # LB_IMAGE (same tag as master), LB_MASTER_HOST, LITEBRICKS_METASTORE_URL (lb_worker), LITEBRICKS_STORAGE_URI, LB_SECRET_KEY_PATH

# Option A: the committed docker-compose.yml. One VM runs several queues (worker-etl, worker-heavy), each its own
# container with its own CPU/RAM slice. Tune the slices in .env (LB_ETL_CPUS/MEM/CONCURRENCY, LB_HEAVY_*).
docker compose up -d
docker compose ps

# Option B: let the VM size the slices itself (weights: heavy gets twice the share of etl)
python3 ../../../scripts/gen_queues.py --target worker-vm --queues etl:1,heavy:2
docker compose -f docker-compose.workers.generated.yml up -d
```

Option A is the file to read and review; to add a queue copy a `worker-*` block in it. Option B rewrites the numbers from `docker`/OS-detected
resources: `--reserve` (default 10 %) keeps CPU/RAM for the OS and the rest is split by weight. Either way each worker container gets hard CPU and RAM
limits and no swap, so a runaway job is killed instead of starving the VM. Re-run the generator after resizing the VM. To make a VM serve a single queue, pass one name.
Do not run A and B together on the same VM (they would start duplicate workers).

## 4. Verify

- UI → **Compute**: each worker appears per queue with its last heartbeat (planned UI).
- Submit a one-task job with `compute = heavy`; confirm it runs on a worker listening to `heavy` and the log shows up in the run page.
- Stop a worker mid-run: after the heartbeat timeout the task must be requeued and finish on another worker.
- Stop all workers of a queue: new runs must sit in `PENDING`, not fail.

## Sizing rules used by `gen_queues.py`

- Per queue: `share = weight / Σ weights`; CPU and RAM = `share × (machine − reserve)`; at least 0.5 CPU and 1 GiB RAM or it refuses.
- Concurrency per worker = `min(floor(cpus), floor(RAM / 1 GiB))`, DuckDB memory limit per task = 55 % of the worker's RAM ÷ concurrency.
- **Disk is advisory.** Docker cannot enforce a per-container disk quota on ordinary volumes; the budget is passed as `LITEBRICKS_DISK_BUDGET_MB` for the
  worker to enforce (clean scratch, refuse tasks) and for you to monitor. Since tables live in object storage, local disk is only scratch and logs.

## Contract the worker code must implement (P11)

| Variable | Meaning |
|---|---|
| `LITEBRICKS_METASTORE_URL` | Postgres DSN for catalog + queue tables (SQLite path when unset: today's behaviour) |
| `LITEBRICKS_STORAGE_URI` | `az://<container>[/<prefix>]` root for Delta tables (local disk when unset). Credentials: `AZURE_STORAGE_ACCOUNT_NAME` + managed identity, or `_KEY` / `_SAS_TOKEN` / `AZURE_STORAGE_CONNECTION_STRING` |
| `LITEBRICKS_SECRET_KEY_FILE` | where to read the Fernet key from |
| `LITEBRICKS_QUEUE`, `litebricks worker --queue --concurrency` | queues to consume, parallel tasks |
| `LITEBRICKS_DUCKDB_MEMORY_LIMIT`, `LITEBRICKS_DUCKDB_THREADS` | per-task engine limits (config.py today hard-codes 2GB / 4) |
| `LITEBRICKS_EXECUTION=queue` | master enqueues instead of running tasks locally |
