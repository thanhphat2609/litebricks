# 0003 The task queue is in SQLite, on one VM

Status: accepted (2026-12-22)

**Context.** Jobs need several queues (small, heavy, interactive) with their own limits, and no task may be lost when a worker dies.

**Decision.** Tasks are rows in the SQLite metastore. A worker *claims* a task and holds a *lease* that it keeps alive every few seconds. When the lease runs out (30 s), the task goes back to the queue; after three dead workers in a row it fails. Every change is one short transaction, so there is no special main process. Redis, Celery and Postgres were not chosen: each is one more service to run on a single VM.

**Consequences.** Easy to run, and easy to test: CI submits 50 runs at once and kills a worker. A task can run twice, so writes must be safe to repeat. Workers on other VMs need Postgres first ([design](../infrastructure/multi-vm.md)).
