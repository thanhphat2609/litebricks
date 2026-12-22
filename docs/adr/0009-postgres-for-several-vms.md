# 0009 Postgres for several VMs, SQLite for one

Status: accepted (2026-12-22). Extends [0003](0003-task-queue-in-sqlite.md).

**Context.** A heavy job must not slow the web app down, so jobs should run on other VMs. SQLite is a file: programs on two machines cannot use it safely.

**Decision.** With `LITEBRICKS_METASTORE_URL` the whole metastore (catalog and queue) is in Postgres. Without it nothing changes.

- **One set of SQL.** `catalog/postgres.py` translates the little that differs. No ORM, and no second copy of the queue.
- **One writer at a time**, as in SQLite: every write transaction takes the same Postgres lock. The rules of the queue stay the same and are tested once for both.
- **Workers pull.** They connect to Postgres on the master; the master knows no worker addresses. Sending tasks to workers would need an open port and a service on each of them.
- **The clock is the database's.** The clocks of two VMs can differ.
- **Backups hold a SQLite file** in both cases, which is also the way from one VM to several.

Not chosen: workers that talk to the master's API (every permission check of the SQL engine would become a request); Redis or Celery (one more service, and the catalog would still need a shared database).

**Consequences.** CI runs the whole backend suite a third time, on Postgres. New SQL must work on both: `ON CONFLICT` instead of `INSERT OR IGNORE`, no `MAX(a, b)`, `store.now()` instead of `time.time()`. The single writer limits the number of tasks per second.
