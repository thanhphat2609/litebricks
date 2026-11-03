# Infrastructure

Everything Docker-related lives here. Build context for the image is the repository root.

```
infrastructure/
  docker/Dockerfile            multi-stage: Node builds the UI, python:3.11-slim runs the server (non-root, healthcheck)
  docker/Dockerfile.dockerignore
  non-prod/                    local dev / CI / demo
    docker-compose.yml         litebricks (built from source) + optional mysql / postgres / sqlserver (profile "dbs")
    .env.example
  prod/                        server deployment
    docker-compose.yml         single VM: pinned image + Caddy (automatic HTTPS); only 80/443 published
    Caddyfile
    .env.example
    multi-vm/master/           master VM: API/UI/scheduler + Postgres + Caddy
    multi-vm/worker/           worker VMs: .env + generated per-queue compose
  scripts/gen_queues.py        sizes one worker per queue from the machine's CPU/RAM/disk
  docs/multi-vm-setup.md       master + worker VM runbook
```

## Non-prod

```powershell
cd infrastructure\non-prod
copy .env.example .env
docker compose up -d --build                    # http://127.0.0.1:8000
docker compose --profile dbs up -d --build      # also starts MySQL, Postgres, SQL Server for connection testing
docker compose exec litebricks cat /data/admin_token    # sign-in token
docker compose down -v                          # wipe everything
```

With the `dbs` profile, create connections using the service name as host (`mysql`, `postgres`, `sqlserver`) and the
credentials from `.env`. This is the way to close the "MySQL / SQL Server / Postgres not verified against live servers" gap.

## Prod

```bash
# CI: docker build -f infrastructure/docker/Dockerfile -t <registry>/litebricks:<tag> . && docker push ...
cd infrastructure/prod
cp .env.example .env        # LB_IMAGE, LB_DOMAIN (DNS must point at the host), ACME_EMAIL
docker compose up -d
docker compose exec litebricks cat /data/admin_token
```

Backup (the `lb_data` volume holds `metastore.db`, Delta tables and **`secret.key`**; without the key stored connection
passwords are unrecoverable):

```bash
docker run --rm -v litebricks-prod_lb_data:/data -v "$PWD":/backup alpine tar czf /backup/lb_data-$(date +%F).tgz -C /data .
```

## Queues sized from the machine (worker pools)

`scripts/gen_queues.py` reads the machine's CPU/RAM/free disk (via `docker info`, so Docker Desktop's real limits), keeps a reserve for the OS and
API/UI, and splits the rest across queues by weight into hard CPU/RAM limits per worker container:

```powershell
python infrastructure\scripts\gen_queues.py --queues default:2,heavy:1,team-x:1 --dry-run   # show the plan
python infrastructure\scripts\gen_queues.py --queues default:2,heavy:1,team-x:1             # writes non-prod\docker-compose.queues.yml
cd infrastructure\non-prod
docker compose -f docker-compose.yml -f docker-compose.queues.yml up -d --build
```

Multiple VMs (master + workers, queue routing, firewall, verification): [docs/multi-vm-setup.md](docs/multi-vm-setup.md), files in `prod/multi-vm/`.
**These need the planned `litebricks worker` command (PLAN.md P11); the generated services will not start on v0.1.0.**

## Caveats

- These files were written without a Docker engine available, so they have **not been built or run yet**. First step on a machine
  with Docker: `docker compose up -d --build` in `non-prod`, then check `docker compose ps` for `healthy`.
- A job is an OS process inside the `litebricks` container with the server's file access (see the security notes in the README).
