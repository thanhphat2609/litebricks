.PHONY: setup api web build test test-azure test-postgres e2e lint lint-api format up down screenshots docs
PY ?= $(if $(wildcard .venv/bin/python),$(CURDIR)/.venv/bin/python,python3)
RUFF ?= $(if $(wildcard .venv/bin/ruff),$(CURDIR)/.venv/bin/ruff,ruff)
NONPROD = infrastructure/non-prod
# the group that may use the Docker socket (0 with Docker Desktop)
DOCKER_GID ?= $(shell stat -Lc %g /var/run/docker.sock 2>/dev/null || echo 0)
TEST_POSTGRES ?= postgresql://litebricks:litebricks@127.0.0.1:5432/litebricks
BACKUPS ?= $(CURDIR)/backups

setup: ## install everything for development into .venv and node_modules
	python3 -m venv .venv && .venv/bin/pip install -e "apps/api[dev]"
	cd apps/web && npm ci
api:  ## run the server on :8000, data in ./lb_data
	$(PY) -m litebricks serve
web:  ## run the web app with reload on :5173 (needs `make api`)
	cd apps/web && npm run dev
build: ## build the web app into the server
	cd apps/web && npm run build
test: ## backend tests + web type check
	cd apps/api && $(PY) -m pytest -o addopts="" -q -n auto
	cd apps/web && npm run typecheck
test-azure: ## the backend tests with all data on Azurite (start it first: see docs/getting-started/development.md)
	cd apps/api && LITEBRICKS_TEST_AZURE=all $(PY) -m pytest -o addopts="" -q -n auto
test-postgres: ## the same with the catalog in Postgres too (needs Azurite and Postgres, see development.md)
	cd apps/api && LITEBRICKS_TEST_AZURE=all LITEBRICKS_TEST_POSTGRES=$(TEST_POSTGRES) \
		$(PY) -m pytest -o addopts="" -q -n auto
e2e:  ## browser tests (needs `make build` and `litebricks` on the PATH)
	cd apps/web && npm run e2e
lint: lint-api ## what CI checks: structure (file length, codemap, links), ruff, prettier
	python3 scripts/check_structure.py
	cd apps/web && npm run lint
lint-api:
	cd apps/api && $(RUFF) check . ../../scripts ../../infrastructure
	cd apps/api && $(RUFF) format --check . ../../scripts ../../infrastructure
format: ## apply ruff and prettier
	cd apps/api && $(RUFF) check --fix . ../../scripts ../../infrastructure
	cd apps/api && $(RUFF) format . ../../scripts ../../infrastructure
	cd apps/web && npm run format
up:   ## start the non-prod stack: LiteBricks, workers, Azurite
	@test -f $(NONPROD)/.env || cp $(NONPROD)/.env.example $(NONPROD)/.env
	DOCKER_GID=$(DOCKER_GID) docker compose -f $(NONPROD)/docker-compose.yml up -d --build
down: ## stop it (data stays)
	docker compose -f $(NONPROD)/docker-compose.yml down
backup: ## back up the running non-prod stack into ./backups (keeps the 7 newest)
	mkdir -p $(BACKUPS)
	docker compose -f $(NONPROD)/docker-compose.yml exec -T litebricks litebricks backup /tmp/backups --keep 1
	docker compose -f $(NONPROD)/docker-compose.yml cp litebricks:/tmp/backups/. $(BACKUPS)
	ls -1 $(BACKUPS)/litebricks-*.tgz | sort -r | tail -n +8 | xargs -r rm --
screenshots: ## refresh docs/images (needs `make build` and `litebricks` on the PATH)
	cd apps/web && npm run screenshots
docs: ## check that the docs site builds
	mkdocs build --strict --site-dir /tmp/litebricks-site
