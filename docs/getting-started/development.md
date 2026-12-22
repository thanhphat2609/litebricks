# Development

## In a Codespace

Open the repository in a Codespace (4 cores and 16 GB, or larger). It installs Docker and starts the non-prod stack: LiteBricks, its workers, Azurite and the three example databases.
Open port 8000 when it appears. **Not tried in a real Codespace yet.**

## On your computer

You need Python 3.11 or newer and Node 22.

```bash
make setup      # .venv and node_modules
```

```bash
make build      # builds the web app into apps/api/litebricks/ui/static
```

```bash
make api        # http://127.0.0.1:8000, data in ./lb_data
```

The admin's access token is in `lb_data/admin_token`. For the web app with reload, also run `make web` and open port 5173.

On Windows without `make`, run the commands from the `Makefile` yourself, for example
`python -m venv .venv` and `.venv\Scripts\pip install -e "apps/api[dev]"`. `scripts\clean.ps1` removes everything that can be built again.

## Before you push

| Command | What it does |
|---|---|
| `make format` | formats Python (ruff) and the web app (prettier) |
| `make lint` | what CI checks: file length, codemap, docs links, ruff, prettier |
| `make test` | backend tests and the web type check |
| `make e2e` | browser tests on a fresh server with an empty data folder |
| `make screenshots` | new pictures in `docs/images` |
| `make docs` | checks that the docs site builds (`pip install mkdocs-material` first) |

`make e2e` and `make screenshots` start `litebricks`, so activate the environment first: `source .venv/bin/activate`. They also need a browser once: `cd apps/web && npx playwright install chromium`.

### The storage tests

Eight tests need Azurite, the Azure Blob emulator, and are skipped without it. To run **every** test with its data on Azurite:

```bash
npx azurite-blob --silent --skipApiVersionCheck
```

```bash
make test-azure
```

To run them with the catalog in Postgres, start an empty Postgres and give its address. Each test makes a database of its own:

```bash
docker run -d -p 5432:5432 -e POSTGRES_USER=litebricks -e POSTGRES_PASSWORD=litebricks postgres:16
```

```bash
make test-postgres
```

### The container tests

They need Docker and the image, and check that a Python cell cannot reach keys, files or the storage:

```bash
docker build -f infrastructure/docker/Dockerfile -t litebricks:local .
```

```bash
cd apps/api && LITEBRICKS_TEST_DOCKER=1 python -m pytest tests/test_sandbox.py
```

## Rules

- Lines have at most 120 characters. App files have at most 300 lines, tests at most 400. Split a file by what its parts do.
- A change is done when the docs match it: this folder, the [codemap](../architecture/codemap.md), the pictures and the README.
