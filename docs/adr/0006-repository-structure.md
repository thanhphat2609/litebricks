# 0006 Repository structure

Status: accepted (2026-12-22)

**Context.** Some files had grown to 1000 lines, and the docs were in four places. [data-platform-dbtcore-ui](https://github.com/thanhphat2609/data-platform-dbtcore-ui) already has a structure that works.

**Decision.** Use the same one: `apps/api`, `apps/web`, `docs`, `infrastructure`, `scripts`, `CLAUDE.md` and a `Makefile`. Files stay small (300 lines, tests 400, lines 120 characters). `scripts/check_structure.py` checks this in CI, and also that every file is in the codemap and that links in the docs work.

Big services are split into parts by what they do (`catalog/grants.py`, `jobs/runs.py`), and one class in `service.py` joins them. Callers still use one object: `rt.catalog`, `rt.jobs`, `rt.sql`.

**Consequences.** Moving between the two projects is easy. A new file needs a line in the codemap, or CI fails.
