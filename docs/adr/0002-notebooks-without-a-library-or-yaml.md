# 0002 Notebooks without a library or YAML

Status: accepted (2026-12-22)

**Context.** The first version had a Python library (`import litebricks`) and YAML pipelines. Users should only need SQL and Polars.

**Decision.** Users write **notebooks**. SQL cells run on DuckDB, Python cells are plain Polars. Results move between cells by name. **Tables are read and written only in SQL cells.** Jobs are graphs of notebooks, made in the UI. There is no special feature for loading data.

**Consequences.** Permissions and lineage go through one place, the SQL engine, and Python needs no storage password. Notebooks in a job pass data through tables. The library and YAML keep working for old jobs but get no new features.
