# Demo: three databases to a lakehouse

A small shop keeps **orders in MySQL**, **customers in PostgreSQL** and **products in SQL Server**. We copy the data (raw), clean it (silver) and answer questions about all three together (gold). Then we show who may see it, what happens when something fails, and where everything runs.

```
MySQL orders ──────────┐   load_orders    -> clean_orders ──────┬─> gold_daily_sales
PostgreSQL customers ──┼─> load_customers -> clean_customers ───┤
SQL Server products ───┘   load_products  -> clean_products ────┴─> gold_revenue_by_country
```

**Watch it first:** [the demo on YouTube](https://youtu.be/lJ3ovZXYmvU) (6:41) shows a shorter version of these parts on three Azure VMs.

**Before you start:** [prepare the demo](demo-setup.md). The three example databases must be running.

| Part | Minutes | You show |
|---|---|---|
| [1](#1-people-and-connections) | 4 | users, tokens, connections, encrypted passwords |
| [2](#2-notebooks) | 8 | SQL in a source database, DuckDB and Polars in one notebook, checks |
| [3](#3-a-nightly-job) | 7 | the graph, schedule, queues, a failure and its repair, parameters |
| [4](#4-ask-questions-and-go-back-in-time) | 5 | SQL editor, history, time travel, restore, lineage |
| [5](#5-share) | 3 | groups and permissions |
| [6](#6-workers) | 6 | Compute, Routing, a worker that dies |
| [7](#7-the-admin) | 4 | alerts, clean-up, audit |
| [8](#8-the-data-is-in-azure) | 3 | Delta tables in the storage account |

That is about 40 minutes. **Only 15 minutes?** Show parts 1 to 3, the lineage in part 4, and Routing in part 6. The [list of all features](#every-feature-and-where-you-show-it) is at the end.

Use two browser windows, one of them private: one for the **admin**, one for the user **demo**.

## 1. People and connections

**As the admin.** On Azure: **Admin > Users & audit**, type `demo`, **Create user**, then **Create token** in its row. Copy the token: it is shown only once. On your computer nothing is needed.

Open the **SQL Editor** and make the three connections. **On Azure:**

```sql
CREATE CONNECTION shop_mysql TYPE mysql OPTIONS (host '10.0.1.10', port '3307', database 'shop', user 'lb', password 'lb_pw');
CREATE CONNECTION crm_postgres TYPE postgres OPTIONS (host '10.0.1.10', port '5433', database 'crm', user 'lb', password 'lb_pw');
CREATE CONNECTION erp_sqlserver TYPE sqlserver OPTIONS (host '10.0.1.10', port '14330', database 'erp', user 'lb', password 'Lb_Str0ng_Pw1', trust_server_certificate 'true');
```

**On your computer:**

```sql
CREATE CONNECTION shop_mysql TYPE mysql OPTIONS (host 'mysql', port '3306', database 'shop', user 'lb', password 'lb_pw');
CREATE CONNECTION crm_postgres TYPE postgres OPTIONS (host 'postgres', port '5432', database 'crm', user 'lb', password 'lb_pw');
CREATE CONNECTION erp_sqlserver TYPE sqlserver OPTIONS (host 'sqlserver', port '1433', database 'erp', user 'lb', password 'Lb_Str0ng_Pw1', trust_server_certificate 'true');
```

- **Connections**: press **Test connection** for each one. The form there does the same as the SQL.
- **Query history**: the passwords are hidden. They are stored encrypted and never shown again.

**As demo**, in the other window: sign in with the token, or on your computer with `demo@gmail.com` and the name **Demo**. Demo has a folder for code and a database `demo` with `raw`, `silver` and `gold`. No admin made them.

**As the admin** again, let demo use the connections:

```sql
GRANT USE CONNECTION ON CONNECTION shop_mysql TO demo;
GRANT USE CONNECTION ON CONNECTION crm_postgres TO demo;
GRANT USE CONNECTION ON CONNECTION erp_sqlserver TO demo;
```

## 2. Notebooks

**As demo.** In **Workspace** press **Import** (the arrow) and choose all files in `infrastructure/example-database/notebooks`.

**Load.** Open `load_orders` and run it cell by cell with **Shift+Enter**. Every cell says which engine runs it:

1. **MySQL**: this SQL runs in the source database. Its result is called `orders`.
2. **DuckDB**: `COPY` writes `orders` to a Parquet file, one folder per day. `:run_date` is a parameter. The same day again replaces its file.
3. **DuckDB**: the table `raw.orders` from these files.

Then **Run all** in `load_customers` and `load_products`. See the files in **Catalog > demo > raw > files**.

**Clean.** Open `clean_customers` and **Run all**. SQL reads the table, **Polars** cleans it, and SQL writes the Polars result by its name. No library and no copying by hand. Then `clean_orders` and `clean_products`. `clean_orders` uses `MERGE`, so running it twice changes nothing, and ends with a **check** cell that lists bad rows.

**Write.** Make a new notebook `try` and show how it helps you:

- type `SELECT * FROM silver.` and choose a table from the suggestions;
- write `SELEC 1` and run it: the wrong line is red;
- change a cell to Python and run `import polars as pl; pl.DataFrame({"n": [1, 2, 3]})`;
- search, sort and download a result; delete a cell and **Undo**; the notebook saves by itself.

**Kept apart.** Run this in a Python cell. It shows no key and no address of the storage:

```python
import os
[k for k in os.environ if "AZURE" in k or "SECRET" in k]
```

## 3. A nightly job

**As demo.** **Jobs > Create job**, name `nightly_sales`. For each of the eight notebooks press **Add task**, choose the notebook and tick what it **runs after**, as in the picture at the top. The graph grows while you click.

- For `gold_revenue_by_country` choose the queue **heavy**, for big tasks. The others stay on `etl`.
- Open *Retries, timeout, own parameters* once, to show it.
- **Schedule**: *Daily at 02:00*. Then **Create job**.

Press **Run now**. The three load tasks run at the same time, then clean, then gold. Each box shows its engines and its memory. Click one for its log, cell by cell, and its checks.

**It fails, and you repair it.** As the admin, take one connection away:

```sql
REVOKE USE CONNECTION ON CONNECTION erp_sqlserver FROM demo;
```

As demo, **Run now**. `load_products` fails and the tasks after it are skipped; orders and customers finish. Open **Home**: the failure is under *Needs your attention*, and **Jobs** in the menu has a number. As the admin, give it back:

```sql
GRANT USE CONNECTION ON CONNECTION erp_sqlserver TO demo;
```

Open the run and press **Repair run (4 tasks)**. Only the four failed and skipped tasks run again.

**An old day again:** on the job, **Run with parameters**, and change `run_date`.

## 4. Ask questions, and go back in time

**As demo**, in the **SQL Editor**. Each statement has its own result:

```sql
SELECT status, count(*) AS n FROM raw.orders GROUP BY status ORDER BY n DESC;
SELECT status, count(*) AS n FROM silver.orders GROUP BY status ORDER BY n DESC;
SELECT * FROM gold.revenue_by_country ORDER BY revenue DESC LIMIT 10;
```

Seven spellings became four, and the last answer uses all three databases.

**Go back in time.** Look at the versions, and break the table on purpose:

```sql
DESCRIBE HISTORY gold.daily_sales;
DELETE FROM gold.daily_sales;
SELECT count(*) FROM gold.daily_sales;
```

Take the highest number of the first result, for example `2`, and bring the table back:

```sql
SELECT count(*) FROM gold.daily_sales VERSION AS OF 2;
RESTORE TABLE gold.daily_sales TO VERSION AS OF 2;
SELECT count(*) FROM gold.daily_sales;
```

**Stop a query.** Run this in a new tab and press **Stop**. The other tabs go on:

```sql
SELECT count(*) FROM range(1000000) a, range(1000000) b;
```

**Lineage.** **Catalog > demo > gold > revenue_by_country > Lineage**: from the table back to the three databases, with the notebook and the cell that wrote each step. Also show the tabs *Sample data*, *History* and *Details* (with **Join small files** when there are many).

## 5. Share

1. **As the admin**, in **Admin > Users & audit**: create the user `guest` and a token for it, and the group `readers`. Press **Change members** and add `guest`. On your computer, `guest` must first sign in once with `guest@gmail.com` and the name **Guest**; then add them.
2. **As demo**: **Catalog > demo > gold > Permissions > Share**, choose `readers`.
3. **As guest**, in a third window: `gold` is under **Shared with me**. `raw` and `silver` are not there.
4. **As the admin**, take `guest` out of the group. After a reload the data is gone for them.

## 6. Workers

**As the admin.** **Compute** shows the engines, the queues, the memory of each machine, and which tasks used the most.

**Admin > Routing** shows how the tasks found a worker: *Now*, *Tasks per machine*, and *One run* with a line of time for each machine. The master does not choose: a worker with a free place takes the task that waited longest.

**A worker dies.** As demo, make a notebook `slow` with one Python cell, and a job with it on the queue `etl`:

```python
import time

for i in range(60):
    print("second", i)
    time.sleep(1)
```

**Run now**, and see in **Admin > Routing** which machine took it. Kill that worker. On Azure, for `worker-1` (`worker-2` is `10.0.1.12`):

```bash
ssh -J azureuser@20.1.2.3 azureuser@10.0.1.11 docker kill litebricks-worker-worker-etl-1
```

On your computer, in `infrastructure/non-prod`:

```bash
docker compose kill worker-etl
```

After 30 seconds without a sign of life the task goes back to the queue, and a free worker starts it again. With one worker VM, or on your computer, start the worker again yourself, or nobody takes the task. On Azure:

```bash
ssh -J azureuser@20.1.2.3 azureuser@10.0.1.11 docker start litebricks-worker-worker-etl-1
```

On your computer:

```bash
docker compose up -d worker-etl
```

**Routing > One run** then shows both: the worker that stopped answering, and the one that finished.

## 7. The admin

**As the admin:**

- **Admin > Lineage**: for each run, which worker ran which version of a notebook, and what it read and wrote.
- **Admin > Alerts**: a failed run can go to a channel in Teams, Slack or Discord. If you have a channel, save its address and press **Send a test**.
- **Admin > Clean-up**: press **Look now**. It lists old runs, queries and files. **Nothing is deleted until an admin ticks it and says yes.** In a new demo the list is empty; say that it is for things older than 30 days or more.
- **Admin > Users & audit**: who did what, for example the `GRANT` and the `RESTORE` of today.
- The dark theme is at the bottom left. On a phone the menu opens over the page.

## 8. The data is in Azure

Only on Azure. In the [Cloud Shell](https://shell.azure.com), in this repository:

```bash
bash infrastructure/prod/azure/check-storage.sh
```

It lists the folders and every Delta table with its version. Now change the source: add an order in MySQL.

```bash
ssh azureuser@20.1.2.3 "cd /opt/litebricks/example-database && docker compose exec -T mysql mysql -ulb -plb_pw shop -e \"INSERT INTO orders VALUES (5001, 1, 1, 2, 'completed', NOW())\""
```

Run `nightly_sales` again, then the script again. The versions went up, and `silver.orders` has 5001 rows.

You can also show **GitHub > Actions**: every change is tested there, and the deploy brings it to the VMs over SSH.

## Every feature, and where you show it

*Script* means that [`verify.py`](demo-setup.md#try-everything-with-one-command) also checks it against the three real databases.

| Feature | Part | Script |
|---|---|---|
| Sign-in with a token; users | 1 | yes |
| Own folder and own database without an admin | 1 | yes |
| Connections to MySQL, PostgreSQL, SQL Server; test; encrypted passwords | 1 | yes |
| Notebooks: SQL in the source, DuckDB, Polars; results by name | 2 | yes |
| Import, suggestions, red line, undo, saving, search and download of results | 2 | browser tests |
| Parquet files in a volume, `MERGE`, checks, parameters | 2 | yes |
| Python cells kept apart from keys | 2 | another test in CI |
| Job graph, tasks at the same time, queues `etl` and `heavy` | 3 | yes |
| Schedule, retries, timeout, own parameters | 3 | other tests in CI |
| A failure, *Needs your attention*, repair | 3 | yes |
| SQL editor: tabs, several results, Stop | 4 | browser tests |
| Query history | 1, 7 | yes |
| History, time travel, restore | 4 | yes |
| Lineage of a table, and of a run | 4, 7 | yes |
| Groups, sharing, permissions | 5 | yes |
| Compute: queues, memory | 6 | yes |
| Routing | 6 | yes |
| A worker dies and the task goes on | 6 | another test in CI |
| Alerts to a channel | 7 | **no real channel tried yet** |
| Clean-up that asks first; audit log | 7 | yes |
| Dark theme, phone | 7 | browser tests |
| Delta tables in Azure Blob | 8 | no; seen on real Azure on 2026-12-25 |
| Deploy from GitHub | 8 | another test in CI; done on real Azure on 2026-12-25 |

Not in the demo: Google sign-in (needs a Google client), backup and restore, and jobs in YAML, the [older way](../guide/jobs.md#older-way-yaml-pipelines).

## If something fails live

| You see | Do |
|---|---|
| A connection test fails | [look at the databases](demo-setup.md#if-something-fails); on Azure, check host `10.0.1.10` and the ports 3307, 5433 and 14330 |
| A task fails | open the run, read its log, fix the notebook, **Repair run** |
| A task waits and nobody takes it | **Compute**: does a worker serve this queue? Start the worker again |
| `CREATE CONNECTION` says it exists | `DROP CONNECTION shop_mysql;` and again |

## What to say if asked

- **Is this Spark?** No. DuckDB runs SQL and Polars runs DataFrames. There is no PySpark.
- **How big can the data be?** Gigabytes. One query runs on one machine; more VMs run more tasks at the same time. See the [benchmark](../operations/benchmark.md).
- **Does every load read the whole table?** Here yes, to keep it simple. For more data, add a `WHERE` to the source query and `MERGE` the result.
- **Can a user's Python read other people's data?** No. It runs in a container of its own, without keys, files of others or a way to the storage.
