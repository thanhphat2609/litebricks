# LiteBricks

A small, Databricks-like platform (not a library) on one VM, or a master VM and worker VMs: FastAPI + DuckDB + Polars + Delta (`apps/api`, package `litebricks`), React + Vite (`apps/web`), Azure Blob only.

- Read `docs/architecture/codemap.md` before working in an area you do not know.
- **Every change updates the docs and keeps the structure.** In the same pull request: the codemap line of each new, moved or removed file; the page in `docs/` that describes the behaviour; `docs/roadmap.md` when a milestone moves; the Mermaid diagram in `README.md` and `docs/architecture/overview.md` (the same diagram) when parts or data flow change; `make screenshots` when the look changes. A decision that is costly to change gets a record in `docs/adr/`.
- **Small files** (CI: `scripts/check_structure.py`): lines at most 120 characters, app files at most 300 lines, tests at most 400. Split by what the parts do. Run `make format` and `make lint`.
- Keep it simple for users: they write notebooks, no YAML and no `litebricks` import. Show which engine runs (DuckDB or Polars). No special feature for loading data.
- User Python never runs in a process that has the metastore or a storage key: only in `sandbox/child.py`, over the pipe. Treat what comes back as data from a stranger, and never use pickle there. Test with `LITEBRICKS_TEST_DOCKER=1`.
- Tables are read and written only through the SQL engine (`engine/sql/`) and `engine/tables.py`; that is where permissions and lineage are. `engine/sql/binder.py` checks every name; never pass user SQL to DuckDB without it. Rows on their way into a table stay a stream (`engine/stream.py`): do not load a whole result.
- `catalog/service.py`, `jobs/service.py`, `jobs/queue.py` and `engine/sql/service.py` join small parts into one class. Put new methods in the fitting part.
- Every change of a task's state is one transaction in `jobs/queue.py` or `jobs/leases.py`. Results count only from the worker that holds the lease. A task can run twice.
- The metastore is SQLite or Postgres (`catalog/store.py`). Write SQL that works on both: `ON CONFLICT`, no `INSERT OR ...`, no `MAX(a, b)`; `store.now()` for times that processes compare. Test with `make test-postgres`.
- Files go through `storage.py` and `filestore.py`, so they work on local disk and on Azure Blob. Test both: `make test` and `make test-azure`.
- Nothing is deleted by itself: LiteBricks may find old things, a person approves (`upkeep/cleanup.py`). A button that deletes asks first.
- Colours only in `apps/web/src/styles/tokens.css`. Fields next to each other line up. See `docs/design/design-system.md`.
- No secrets in code, logs or commits. Placeholders only; only the user sets `PROD_DEPLOY_ENABLED` to `true`.
- Say what is not tested (real Azure, prod files). Write docs in plain words; many readers do not have English as their first language.
- Milestones are built one at a time, each with its own green pull request.
