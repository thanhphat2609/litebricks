# Infrastructure

Everything Docker-related lives here. Build context for the image is the repository root.

```
infrastructure/
  docker/Dockerfile            multi-stage: Node builds the UI, python:3.11-slim runs the server (non-root, healthcheck)
  docker/Dockerfile.dockerignore
  non-prod/                    local dev / CI / demo, ONE compose file
    docker-compose.yml         litebricks + profile "workers" (queue workers)
    .env.example
    example-sources/           demo source databases (MySQL shop, PostgreSQL crm, SQL Server erp), their init SQL,
                               the ETL scripts (etl/), and verify.py (runs the happy path through the API)
  prod/multi-vm/               production = master VM + worker VMs (there is no single-VM prod file)
    master/                    API/UI/scheduler + Postgres + Caddy (HTTPS): docker-compose.yml, Caddyfile, .env.example
    worker/                    docker-compose.yml with several queue workers on one VM, .env.example
  scripts/gen_queues.py        optional: sizes one worker per queue from the machine's CPU/RAM/disk
  docs/multi-vm-setup.md       master + worker VM runbook
```

## Non-prod

```powershell
cd infrastructure\non-prod
copy .env.example .env
docker compose up -d --build                      # LiteBricks + Azurite (Azure Blob emulator), http://127.0.0.1:8000
docker compose --profile workers up -d --build    # + queue workers: worker-default, worker-heavy
docker compose exec litebricks cat /data/admin_token    # sign-in token
docker compose down -v                            # wipe everything
```

Tables, workspace, volumes and run logs are stored in Azure Blob in every environment: here in the `azurite` container (`LITEBRICKS_STORAGE_URI` and `AZURE_STORAGE_CONNECTION_STRING` in `.env`), in prod in a real storage account
(same variables, see the comments in the `.env.example` files). To use a real account locally, change those two values and skip Azurite.

The demo's source databases are a second compose file: `example-sources/` (start LiteBricks first, it creates the shared network
`litebricks-net`; then `cd example-sources; copy .env.example .env; docker compose up -d`). LiteBricks reaches them with the host names
`mysql`, `postgres`, `sqlserver`. The step-by-step demo using them is [docs/DEMO.md](../docs/DEMO.md).

The `workers` profile runs one container per queue on the same machine, sharing the `lb_data` volume, each with its own CPU/RAM slice and
concurrency (`LB_DEFAULT_*`, `LB_HEAVY_*` in `.env`). To add a queue copy a `worker-*` block in `docker-compose.yml`.

**How many workers?** Set `LB_DEFAULT_WORKERS` / `LB_HEAVY_WORKERS` in `.env` (or `docker compose --profile workers up -d --scale worker-heavy=3`).
The slice (`LB_*_CPUS`, `LB_*_MEM`) applies **per worker**, so total use = workers x slice. Check what fits before you start:

```powershell
python infrastructure\scripts\worker_capacity.py                                         # max workers per queue on this machine
python infrastructure\scripts\worker_capacity.py --workers default=3,heavy=1             # FITS / DOES NOT FIT + parallel task count
```
Parallel tasks per queue = workers x concurrency (`LB_*_CONCURRENCY`). The script reads the CPU/RAM Docker Desktop actually grants (Settings > Resources).

## Prod

Production is a master VM plus one or more worker VMs: see [docs/multi-vm-setup.md](docs/multi-vm-setup.md).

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

The committed compose files use fixed slices from `.env`. `scripts/gen_queues.py` can instead read the machine's CPU/RAM/free disk (via `docker info`,
so Docker Desktop's real limits), keep a reserve for the OS and API/UI, and split the rest across queues by weight into hard CPU/RAM limits.
It writes git-ignored `*.generated.yml` files:

```powershell
python infrastructure\scripts\gen_queues.py --queues default:2,heavy:1,team-x:1 --dry-run   # show the plan
python infrastructure\scripts\gen_queues.py --queues default:2,heavy:1,team-x:1             # writes non-prod\docker-compose.queues.generated.yml
cd infrastructure\non-prod
docker compose -f docker-compose.yml -f docker-compose.queues.generated.yml --profile workers up -d --build
```
(Do not combine it with the built-in `worker-default` / `worker-heavy` services: both would start workers on the same queues.)

**The workers need the planned `litebricks worker` command (PLAN.md P11). Until it exists, `workers` containers exit immediately on v0.1.0.**

## Caveats

- CI builds the image and starts the non-prod stack plus the three example databases, then runs the demo path through the API. **Not run anywhere yet:** the `workers`
  profile (only `docker compose config` is checked), the `prod/multi-vm` files (same), and Docker Desktop on Windows. On a Docker machine start with `docker compose up -d --build` in `non-prod` and check `docker compose ps` for `healthy`.
- A job is an OS process inside the `litebricks` container with the server's file access (see the security notes in the README).
