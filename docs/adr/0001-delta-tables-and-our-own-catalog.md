# 0001 Delta tables and our own catalog

Status: accepted

**Context.** We want Databricks' ideas (catalog.schema.table, permissions, history) without a Java service or a cluster.

**Decision.** Tables are **Delta Lake** through `deltalake` (delta-rs), which both Polars and DuckDB can read. The catalog is ours, on **SQLite**.

| Not chosen | Why |
|---|---|
| Unity Catalog OSS, Hive Metastore | Java services, heavy for one VM |
| Iceberg REST catalogs | one more service; writing Iceberg from Polars and DuckDB was uneven |
| DuckLake | young, and only DuckDB can use it |

SQL is parsed with sqlglot, every table is checked for permission, and DuckDB reads it as a lazy Arrow dataset in a locked connection.

**Consequences.** Nothing to operate, and tables can be copied to real Databricks. One VM only, until the catalog moves to Postgres. The SQL dialect is DuckDB's, not Spark's.
