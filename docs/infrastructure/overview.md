# Infrastructure

Everything for Docker is in `infrastructure/`. Build context for the image is the repository root.

```
infrastructure/
  docker/Dockerfile            multi-stage: Node builds the UI, python:3.11-slim runs the server (non-root, healthcheck)
  docker/Dockerfile.dockerignore
  non-prod/                    local dev / CI / demo, ONE compose file
    docker-compose.yml         litebricks + Azurite + one worker per queue
    .env.example
    example-sources/           demo source databases (MySQL shop, PostgreSQL crm, SQL Server erp), their init SQL,
                               the demo notebooks, and verify.py (runs the happy path through the API)
  prod/multi-vm/               production = master VM + worker VMs (there is no single-VM prod file)
    master/                    API/UI/scheduler + Postgres + Caddy (HTTPS): docker-compose.yml, Caddyfile, .env.example
    worker/                    docker-compose.yml with several queue workers on one VM, .env.example
  scripts/gen_queues.py        optional: sizes one worker per queue from the machine's CPU/RAM/disk
```

## Non-prod

```powershell
cd infrastructure\non-prod
copy .env.example .env
docker compose up -d --build                      # LiteBricks, its workers and Azurite (Azure Blob emulator), http://127.0.0.1:8000
docker compose exec litebricks cat /data/admin_token    # sign-in token
docker compose down -v                            # wipe everything
```

Tables, workspace, volumes and run logs are stored in Azure Blob in every environment: here in the `azurite` container (`LITEBRICKS_STORAGE_URI` and `AZURE_STORAGE_CONNECTION_STRING` in `.env`), in prod in a real storage account
(same variables, see the comments in the `.env.example` files). To use a real account locally, change those two values and skip Azurite.

The demo's source databases are a second compose file: `example-sources/` (start LiteBricks first, it creates the shared network
`litebricks-net`; then `cd example-sources; copy .env.example .env; docker compose up -d`). LiteBricks reaches them with the host names
`mysql`, `postgres`, `sqlserver`. The step-by-step demo using them is [the demo](../getting-started/demo.md).

The server only queues job tasks (`LITEBRICKS_EXECUTION=queue`). The `worker-etl` and `worker-heavy` containers run them, sharing the `lb_data` volume,
each with a **hard** CPU/RAM limit and its own concurrency (`LB_ETL_*`, `LB_HEAVY_*` in `.env`). A job task picks its queue in the UI; `etl` is the default.
The user's Python runs outside the worker, in a container of its own with `LB_PYTHON_MEM` and `LB_PYTHON_CPUS` ([why](../adr/0007-python-cells-in-containers.md)).
If a worker dies, its tasks go back to the queue after 30 seconds and another worker (or the restarted one) runs them again, so writes must be safe to
repeat. To add a queue, copy a `worker-*` block in `docker-compose.yml` and add the name to `LITEBRICKS_QUEUES` in `.env`.
`worker-interactive` runs open notebooks: `LB_NOTEBOOKS` (4) at once, limits in `LB_NOTEBOOK_*`. Notebooks share this container's memory, so raise
`LB_NOTEBOOK_MEM` together with their number.
Without Docker, `litebricks serve` runs tasks itself and needs no worker.

**How many workers?** Set `LB_ETL_WORKERS` / `LB_HEAVY_WORKERS` in `.env` (or `docker compose up -d --scale worker-heavy=3`).
The slice (`LB_*_CPUS`, `LB_*_MEM`) applies **per worker**, so total use = workers x slice. Check what fits before you start:

```powershell
python infrastructure\scripts\worker_capacity.py                                         # max workers per queue on this machine
python infrastructure\scripts\worker_capacity.py --workers etl=3,heavy=1             # FITS / DOES NOT FIT + parallel task count
```
Parallel tasks per queue = workers x concurrency (`LB_*_CONCURRENCY`). The script reads the CPU/RAM Docker Desktop actually grants (Settings > Resources).

## Prod

Production is a master VM plus one or more worker VMs: see [Many VMs](multi-vm.md).

```bash
# CI: docker build -f infrastructure/docker/Dockerfile -t <registry>/litebricks:<tag> . && docker push ...
cd infrastructure/prod/multi-vm/master && cp .env.example .env && docker compose up -d     # master VM
cd infrastructure/prod/multi-vm/worker && cp .env.example .env && docker compose up -d     # each worker VM (several queues per VM)
```

Backup the master's `lb_data` volume (holds **`secret.key`**; without it stored connection passwords are unrecoverable) and the Postgres volume:

```bash
docker run --rm -v litebricks-master_lb_data:/data -v "$PWD":/backup alpine tar czf /backup/lb_data-$(date +%F).tgz -C /data .
```

## Queues sized from the machine (optional)

The committed compose files use fixed slices from `.env`. `infrastructure/scripts/gen_queues.py` can instead read the machine's CPU/RAM/free disk (via `docker info`,
so Docker Desktop's real limits), keep a reserve for the OS and API/UI, and split the rest across queues by weight into hard CPU/RAM limits.
It writes git-ignored `*.generated.yml` files:

```powershell
python infrastructure\scripts\gen_queues.py --queues etl:2,heavy:1,team-x:1 --dry-run   # show the plan
python infrastructure\scripts\gen_queues.py --queues etl:2,heavy:1,team-x:1             # writes non-prod\docker-compose.queues.generated.yml
cd infrastructure\non-prod
docker compose -f docker-compose.yml -f docker-compose.queues.generated.yml up -d --build
```
The generated file replaces the sizes of `worker-etl` / `worker-heavy`. Put custom queue names in `LITEBRICKS_QUEUES` in `.env`.

## Caveats

- CI builds the image and starts the non-prod stack plus the three example databases, then runs the demo path through the API with the queue workers, and kills a worker to
  check that it is replaced. **Not run anywhere yet:** the `prod/multi-vm` files (only `docker compose config` is checked) and Docker Desktop on Windows. On a Docker machine start with `docker compose up -d --build` in `non-prod` and check `docker compose ps` for `healthy`.
- A job is an OS process inside the `litebricks` container with the server's file access (see [Production](../operations/production.md)).
