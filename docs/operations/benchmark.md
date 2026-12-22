# Benchmark

How fast LiteBricks is on one small machine, and how much memory a task needs.

**Machine:** a cloud VM with 4 CPUs (Intel Xeon, 2.1 GHz), 16 GB of RAM and a local SSD. **Not Azure Blob:** there, reading also depends on the network. Real Azure numbers come with milestone 8.
**Size:** the rows as CSV text, as in the TPC-H benchmark. As Delta files they are about five times smaller here, because the made-up data has few different values. Measured 2026-12-22.

## Results

Each step ran as a process of its own, like a job task. The first number is the time, the second is the most memory the process used.

| | 1 GB | 10 GB | 100 GB | 100 GB |
|---|---|---|---|---|
| Rows | 13 million | 130 million | 1,300 million | 1,300 million |
| Size as Delta files | 0.2 GB | 1.9 GB | 18.6 GB | 18.6 GB |
| **DuckDB memory limit** | **2 GB** (default) | **2 GB** | **2 GB** | **8 GB** |
| Load: make the rows and write them | 2.8 s · 0.4 GB | 25.9 s · 0.5 GB | 295 s · 0.6 GB | 309 s · 0.5 GB |
| `GROUP BY status` over the whole table | 0.3 s · 0.7 GB | 2.2 s · 1.1 GB | 22.7 s · 1.1 GB | 27.2 s · 1.2 GB |
| One week of two years | 0.1 s · 0.3 GB | 0.1 s · 0.3 GB | 0.3 s · 0.6 GB | 0.3 s · 0.6 GB |
| `JOIN` with a customer table, top 20 | 0.5 s · 0.7 GB | 4.8 s · 1.7 GB | 213 s · 3.5 GB | 65 s · 4.1 GB |
| `GROUP BY customer` (a group for every 30 rows) | 0.5 s · 1.0 GB | 6.9 s · 3.0 GB | **failed**: 30 GB of free disk was not enough | **failed**, the same |
| Write a summary table, day x product | 0.5 s · 0.9 GB | 1.9 s · 1.4 GB | 17.3 s · 1.6 GB | 19.5 s · 1.7 GB |
| `MERGE` 100,000 changed rows | 0.6 s · 0.6 GB | 1.4 s · 1.0 GB | 1.8 s · 1.0 GB | 1.9 s · 1.0 GB |
| One week to Polars, `group_by` there | 0.5 s · 0.6 + 0.1 GB | 0.9 s · 1.0 + 0.3 GB | 4.3 s · 3.4 + 1.6 GB | 4.8 s · 3.6 + 1.6 GB |

At 1 and 10 GB each query ran three times and the middle time counts; at 100 GB every step ran once. The differences of a few seconds between the two 100 GB columns are normal variation.

### Many small files

500 inserts of 1,000 rows each, then the same query before and after `OPTIMIZE`:

| | Time (middle of 3) |
|---|---|
| 500 inserts, 1,000 rows each | 25.2 s, so 50 ms for each |
| Query on 500 files | 0.14 s |
| `OPTIMIZE` | 0.10 s |
| The same query on 1 file | 0.06 s |

On Azure Blob each file is a request over the network, so we expect a larger difference there. **Not measured yet.**

## What this means

- **Up to 10 GB:** no thinking needed. Every step ends in seconds with the default limit, except the first load.
- **100 GB works for most steps:** loading, reading a part, summaries, `MERGE` and a week in Polars. Loading needs the same memory at 1 GB and at 100 GB, because tables are written as a stream.
- **The limit is a query that must remember very much:** a `JOIN` or `GROUP BY` with tens of millions of keys. More memory helped the `JOIN` (65 s, not 213 s). The large `GROUP BY` needs more free disk than this machine had. Work in parts there (month by month), or use a machine with more memory and disk.
- **Select days, not everything.** One week took 0.3 s in a table of 1,300 million rows, because Delta knows which files hold which days. That works when rows arrive day by day, as they usually do.
- **Give large tables to `heavy`**, and give that queue more memory.

## Measure your own machine

```bash
python scripts/benchmark.py 1 10
```

```bash
python scripts/benchmark.py 100 --memory 8GB --home /mnt/data/bench
```

It needs LiteBricks installed (`make setup`), makes its own data, and removes it at the end. `--small-files` measures compaction.
