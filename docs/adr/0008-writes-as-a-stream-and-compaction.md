# 0008 Tables are written as a stream and compacted after the write

Status: accepted (2026-12-22)

**Context.** `CREATE TABLE ... AS` and `INSERT ... SELECT` first loaded the whole result into memory. On one VM that limits the size of a table to the free memory. And each write adds files, so a table that gets a few rows every minute becomes slow.

**Decision.**

1. DuckDB gives the result in batches of 100,000 rows and delta-rs writes each one at once. Making a table of 30 million rows needed 1.6 GB before and 0.5 GB now.
2. After a write, LiteBricks counts the files under 32 MB. When joining them would save 50 or more, it does that at once, in the same process (`LITEBRICKS_COMPACT_FILES`).

| Not chosen | Why |
|---|---|
| A nightly job that compacts every table | one more thing that runs, and slow until the night |
| Compact after every write | a small insert would rewrite the same rows again and again |
| Delete old files by itself | it would take away time travel; `VACUUM` stays a choice of the user |

**Consequences.**

- An error in the middle of a query comes after the first files are written. The Delta commit is last, so the table does not change; `VACUUM` removes the files.
- One write in about 50 takes a little longer.
- When two writers meet, compaction gives up without an error, and the next write tries again.
- `MERGE` still holds its source rows in memory, and so do named SQL cells whose result goes to Python.
