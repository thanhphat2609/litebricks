# Benchmark

How fast LiteBricks is on one small machine, and how much memory a task needs.

**Machine:** a cloud VM with 4 CPUs (Intel Xeon, 2.1 GHz), 16 GB of RAM and a local SSD. **Not Azure Blob:** there, reading also depends on the network. Real Azure numbers come with milestone 7.
**Size:** the rows as CSV text, as in the TPC-H benchmark. As Delta files they are about five times smaller here, because the made-up data has few different values. Measured 2026-12-22.

## Results

Each step ran as a process of its own, like a job task. The first number is the time, the second is the most memory the process used.

| | 1 GB | 10 GB | 100 GB |
|---|---|---|---|
| Rows | 13 million | 130 million | 1,300 million |
| Size as Delta files | 0.2 GB | 1.9 GB | 18.6 GB |
| **DuckDB memory limit** | **2 GB** (default) | **2 GB** | **2 GB** |
| Load: make the rows and write them | 2.8 s · 0.4 GB | 25.9 s · 0.5 GB | 295 s · 0.6 GB |
| `GROUP BY status` over the whole table | 0.3 s · 0.7 GB | 2.2 s · 1.1 GB | 22.7 s · 1.1 GB |
| One week of two years | 0.1 s · 0.3 GB | 0.1 s · 0.3 GB | 0.3 s · 0.6 GB |
| `JOIN` with a customer table, top 20 | 0.5 s · 0.7 GB | 4.8 s · 1.7 GB | 213 s · 3.5 GB |
| `GROUP BY customer` (a group for every 30 rows) | 0.5 s · 1.0 GB | 6.9 s · 3.0 GB | **failed**: 30 GB of free disk was not enough |
| Write a summary table, day x product | 0.5 s · 0.9 GB | 1.9 s · 1.4 GB | 17.3 s · 1.6 GB |
| `MERGE` 100,000 changed rows | 0.6 s · 0.6 GB | 1.4 s · 1.0 GB | 1.8 s · 1.0 GB |
| One week to Polars, `group_by` there | 0.5 s · 0.6 + 0.1 GB | 0.9 s · 1.0 + 0.3 GB | 4.3 s · 3.4 + 1.6 GB |
