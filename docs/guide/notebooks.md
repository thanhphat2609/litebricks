# Notebooks

**Workspace > New notebook.** A notebook has SQL and Python cells, and every cell shows the engine that runs it:

| Cell | Engine | Use it to |
|---|---|---|
| SQL | **DuckDB** | read and write tables, load files, build models |
| SQL with *Run in* set to a connection | that database (MySQL, PostgreSQL, SQL Server, SQLite) | read from a source system |
| Python | **Polars** (plain Polars code, no LiteBricks library) | transform data, call an API, anything Python can do |

![A notebook with SQL and Python cells](../images/ui-notebook.png)

## Cells share their results by name

- Give a SQL cell a **result name** and Python cells get it as a Polars `LazyFrame`.
- SQL cells can read any Polars frame by its name: `CREATE OR REPLACE TABLE gold.top AS SELECT * FROM top`.
- Tables are read and written in SQL cells. That is how permissions and lineage work without a library.

Names without a database mean your own: `silver.orders` is `<you>.silver.orders`.

## Load data

There is no special command for loading. Write it the way you like, for example one Parquet folder per day:

```sql
COPY orders TO '/Volumes/<you>/raw/files/orders/ingestion_date=:run_date/orders.parquet' (FORMAT parquet)
```

A task can run twice (a retry, or a worker that died), so replace a day or use `MERGE`; do not only append.

## Parameters and checks

- **Parameters:** `:name` in SQL and `params["name"]` in Python. `run_date` (the day of the run, `2026-12-22`) is always there. For a default value write
  `params.setdefault("country", "VN")` in a Python cell; a value set on the job wins. Parameters also work inside `'/Volumes/...'` paths.
- **Check cells** are queries for bad rows. A check passes when there are none; otherwise it shows the rows and the notebook stops with an error.

## Write code

| Do this | To |
|---|---|
| **Ctrl+Enter** (Mac: Cmd) | run the cell |
| **Shift+Enter** | run the cell and go to the next one; after the last cell a new one is added |
| type, or **Ctrl+Space** | get suggestions: tables, columns, and results of other cells |
| **⋯** on a cell | run all above or below, duplicate, change the kind, move, delete |

- The notebook **saves by itself**, a moment after you stop typing. The toolbar says *Saved*, *Saving…* or *Not saved*.
- **Undo** appears where a cell was deleted, until you delete another one or leave the notebook.
- After an error, the line it is about is red in the cell.
- *Changed since it ran* means the result below belongs to older code.

## Good to know

- Python cells run apart from the server and keep their variables. They can use the internet, but no other database, no storage key and nobody else's files.
- They get a copy of the files next to the notebook (up to 50 MB), so `import helper` works. Files that a cell writes are gone when the notebook closes: save data in a table.
- When Python uses too much memory, only Python stops. Its variables are gone; run the cells again.
- **Stop** ends the running cell, **Restart** forgets the variables. After 30 minutes without use it is closed; results stay visible.
- The file (`orders.nb.py`) is plain text in the `# %%` format, so it works in git and in other editors:

```python
# %% [sql] orders
# SELECT * FROM silver.orders WHERE status = 'completed'

# %% [python]
import polars as pl
top = orders.group_by("customer_id").agg(pl.col("amount").sum().alias("total"))

# %% [sql]
# CREATE OR REPLACE TABLE gold.top_customers AS SELECT * FROM top
```

- SQL is DuckDB's, with Databricks-style commands on top (`MERGE`, `DESCRIBE HISTORY`, `VERSION AS OF`, `OPTIMIZE`, `GRANT`). Spark-only SQL and stored procedures give a clear error.
