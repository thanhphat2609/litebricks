# Demo runbook: three databases to a lakehouse

The story: a small shop keeps **orders in MySQL**, **customers in PostgreSQL** and the **product catalogue in SQL Server**.
We connect to all three, copy the data (raw), clean it (silver) and build business tables across the three systems (gold).
Everything is done in **notebooks**: SQL cells run on DuckDB, Python cells use Polars. No YAML and no special library.

```
MySQL shop.orders ──────────┐   load_orders    -> clean_orders ──────┬─> gold_daily_sales
PostgreSQL crm.customers ───┼─> load_customers -> clean_customers ───┤
SQL Server erp.products ────┘   load_products  -> clean_products ────┴─> gold_revenue_by_country
```

**Status of this runbook.** CI runs all of it through the API against real MySQL, PostgreSQL and SQL Server containers (`example-sources/verify.py`), and a browser test
runs a notebook in the UI. Docker Desktop on Windows is the one thing nobody has run yet, so rehearse Part A once.

## Part A. Set up (do this the day before; about 15 minutes, mostly image downloads)

| # | Step | Command (PowerShell) | You should see |
|---|---|---|---|
| 1 | Prerequisites | Docker Desktop running with at least 8 GB RAM (SQL Server alone needs 2 GB); ports 8000 free | `docker version` prints client and server |
| 2 | Start LiteBricks **first** | `cd infrastructure\non-prod; copy .env.example .env; docker compose up -d --build` | first build takes several minutes; it starts LiteBricks and Azurite (the Azure Blob emulator that holds the Delta tables) and creates the shared network `litebricks-net` |
| 3 | Wait for healthy | `docker compose ps` | `litebricks` is `healthy` |
| 4 | Know how to sign in | nothing to run: the demo uses email sign-in (`LITEBRICKS_AUTH_MODE=email` in `non-prod\.env`). Fallback token: `docker compose exec litebricks cat /data/admin_token` | `admin@gmail.com` opens the Admin pages; any other Gmail address is asked for a name once |
| 5 | Start the three source databases | `cd example-sources; copy .env.example .env; docker compose up -d` | the first start downloads about 2 GB of images |
| 6 | Wait for the data to load | `docker compose ps -a` (repeat) | `mysql`, `postgres`, `sqlserver` are `healthy` and `sqlserver-init` is `Exited (0)` |
| 7 | Check the source data | commands below | 5000, 400 and 40 |
| 8 | Open the app | http://127.0.0.1:8000, sign in with `admin@gmail.com` | the app opens with an **Admin** entry in the sidebar; Catalog shows only `main` > `default` |

Step 7 (from `infrastructure\non-prod\example-sources`):

```powershell
docker compose exec mysql mysql -ulb -plb_pw shop -e "SELECT count(*) FROM orders"                                   # 5000
docker compose exec postgres psql -U lb -d crm -c "SELECT count(*) FROM customers"                                    # 400
docker compose exec sqlserver /opt/mssql-tools18/bin/sqlcmd -C -S localhost -U lb -P Lb_Str0ng_Pw1 -d erp -Q "SELECT count(*) FROM dbo.products"   # 40
```

The sources are deliberately messy so the silver layer has work to do: order status in mixed case (`Shipped `, `COMPLETED`), customers
with several versions and mixed-case names, e-mails and country codes, product categories in mixed case, some inactive products.

**Optional rehearsal that does Part B by script** (from the repo root): `python infrastructure\non-prod\example-sources\verify.py run --token <admin token>`.
It leaves the connections, the user `demo`, their tables and the job behind, so before the real demo reset LiteBricks with `docker compose down -v` in
`infrastructure\non-prod`, then `docker compose up -d` (the source databases can keep running).

If port 8000 is taken set `LB_PORT=8080` in `non-prod\.env`. If a database does not come up, `docker compose logs <service>` in `example-sources`.

## Part B. Happy path (about 15 minutes)

| Time | Step | Message |
|---|---|---|
| 0:00 | Intro: architecture diagram in the README | DuckDB, Polars and Delta on one machine. Databricks concepts, no cluster, no JVM |
| 1:00 | 1. The admin creates and shares three connections | Passwords are encrypted and never shown again |
| 3:00 | 2. A new user signs in | Their own code folder and database, with no admin step |
| 4:00 | 3. Load: one notebook step by step | A SQL cell can run in MySQL, the next one on DuckDB |
| 7:00 | 4. Clean and build | SQL or Polars, your choice; each cell shows its engine |
| 10:00 | 5. Create the nightly job by clicking, run it, repair it | The three load notebooks run at the same time; repair runs only what failed |
| 12:00 | 6. Explore the results | Raw versus silver, gold, history and time travel |
| 14:00 | 7. Lineage | Where did this number come from? |

### 1. Create and share the connections (as `admin@gmail.com`)

Open **SQL Editor** and run this, or use the **Connections** page (Create connection, then its Permissions tab).
The host names are the container names on the Docker network.

```sql
CREATE CONNECTION shop_mysql TYPE mysql OPTIONS (host 'mysql', port '3306', database 'shop', user 'lb', password 'lb_pw');
CREATE CONNECTION crm_postgres TYPE postgres OPTIONS (host 'postgres', port '5432', database 'crm', user 'lb', password 'lb_pw');
CREATE CONNECTION erp_sqlserver TYPE sqlserver OPTIONS (host 'sqlserver', port '1433', database 'erp', user 'lb', password 'Lb_Str0ng_Pw1', trust_server_certificate 'true');
```

On the **Connections** page press **Test connection** for each: all three must say *Connection successful*.
(`trust_server_certificate` is needed because the SQL Server container uses a self-signed certificate.)
Point out in **Query history** that the passwords are masked.

### 2. Sign in as a new user

Sign out, sign in with `demo@gmail.com` and give the name **Demo**. The user now has the folder `Users/demo` and the database `demo` with the schemas `raw`, `silver`
and `gold`. (The notebooks write files to `/Volumes/demo/...`; with another name, change that path in `load_orders`.)

The admin must allow this user to use the connections. As admin (a second browser window is handy):

```sql
GRANT USE CONNECTION ON CONNECTION shop_mysql TO demo;
GRANT USE CONNECTION ON CONNECTION crm_postgres TO demo;
GRANT USE CONNECTION ON CONNECTION erp_sqlserver TO demo;
```

### 3. Load

In **Workspace** press **Import** (the arrow icon) and choose all files in `infrastructure\non-prod\example-sources\notebooks`.
Open **load_orders** and run it cell by cell (Ctrl+Enter):

1. The first cell has the badge **MySQL**: it runs in the source database and its result is called `orders`.
2. The next cell runs on **DuckDB**. `COPY` writes `orders` to a Parquet file in a volume, one folder per `ingestion_date`. `:run_date` is the day of the run,
   so running the same day again replaces that day's file.
3. The last cell makes the table `raw.orders` from those files.

This is plain SQL that the user wrote, not a feature: change the query, the format or the table as you like. `load_customers` and `load_products` skip the files and
write a table directly. Press **Run all** in both.

### 4. Clean and build

| Notebook | Engine | Shows |
|---|---|---|
| `clean_orders` | DuckDB | one row per order, tidy status, then `MERGE` into `silver.orders`: running it twice changes nothing. A **check** cell at the end lists bad rows; there must be none |
| `clean_customers` | DuckDB, Polars, DuckDB | SQL reads the table, plain Polars cleans it, SQL writes the result |
| `clean_products` | DuckDB, Polars, DuckDB | the same for products |
| `gold_daily_sales` | DuckDB | orders from MySQL with prices from SQL Server |
| `gold_revenue_by_country` | DuckDB | all three sources in one table |

Open `clean_customers`: the named SQL result `changes` is a Polars LazyFrame in the Python cell, and the Polars frame `customers` can be read by name in the last SQL cell.

### 5. Create the job and run it

**Jobs > Create job**, name `nightly_sales`. For each notebook press **Add task**, choose the notebook (the task takes its name) and tick what it **runs after**, as in
the picture at the top. The graph grows while you click. Under **Schedule** choose *Daily at 02:00*, then **Create job** and **Run now**.

The three load notebooks run at the same time, then the clean ones, then gold. Each task shows its engines and its data checks; click a task for its log, cell by cell.

**Show a failure and a repair:** as admin run `REVOKE USE CONNECTION ON CONNECTION erp_sqlserver FROM demo;`, then **Run now**. `load_products` fails and the tasks after it are
skipped, while orders and customers finish. Grant it again and press **Repair run (4 tasks)**: only the failed and skipped tasks run again.

**Load an old day again:** **Run with parameters** and change `run_date`.

### 6. Explore the results

In the **SQL Editor** (it starts in the user's own database):

```sql
-- the mess in raw (7 spellings of 4 statuses) versus the clean silver
SELECT status, count(*) AS n FROM raw.orders GROUP BY status ORDER BY n DESC;
SELECT status, count(*) AS n FROM silver.orders GROUP BY status ORDER BY n DESC;

-- 400 CRM rows became 300 customers (latest version of each)
SELECT count(*) AS change_rows, count(DISTINCT customer_id) AS customers FROM raw.customers;
SELECT * FROM silver.customers ORDER BY customer_id LIMIT 5;

-- gold
SELECT * FROM gold.revenue_by_country ORDER BY revenue DESC LIMIT 10;

-- Delta history and time travel
DESCRIBE HISTORY gold.daily_sales;
SELECT count(*) FROM gold.daily_sales VERSION AS OF 0;
```

### 7. Lineage

**Catalog** > `demo` > `gold` > `revenue_by_country` > **Lineage**: gold comes from the three silver tables, each silver table from its raw table, and each raw table from its source
database. It is recorded by itself, also through Python cells, and shows the notebook and cell that wrote the table. **Admin > Lineage** (admin only) shows for each run which worker ran each notebook, its version, and what it read and wrote. **Admin > Routing** shows how the tasks were shared between the workers.

## Part C. Optional extras (not part of the CI check, rehearse first)

- **Change the source and re-run.** Add an order in MySQL, run the job again, and silver goes from 5000 to 5001 orders:
  `docker compose exec mysql mysql -ulb -plb_pw shop -e "INSERT INTO orders VALUES (5001, 1, 1, 2, 'completed', NOW())"` (from `example-sources`).
- **Permissions.** Sign in as a third user: the database `demo` is not there. As `demo`, open **Catalog > gold > Permissions > Share** and share it with them for reading:
  it appears under **Shared with me**, and `raw` stays private.

## If something fails live

| Symptom | Fix |
|---|---|
| Test connection fails for one database | `docker compose ps -a` in `example-sources`; the container must be `healthy` (SQL Server takes up to a minute); `docker compose logs <service>` |
| `network litebricks-net ... could not be found` when starting the sources | Start LiteBricks first (Part A step 2) |
| A task fails | Open the run and read the log of the failed task. Fix the notebook and press **Repair run** |
| `CREATE CONNECTION` says it already exists | `DROP CONNECTION shop_mysql;` and create it again |
| LiteBricks is stuck, or says it cannot reach Azure storage | `docker compose restart azurite litebricks` in `non-prod` (`docker compose ps` must show `azurite` running) |
| Full reset | `docker compose down -v` in `non-prod` (LiteBricks data) and/or in `example-sources` (the databases), then Part A |

## What to say if asked

- **Not Spark:** DuckDB runs SQL and Polars does DataFrames; there is no PySpark API.
- **Every load reads the whole table** here to keep the demo simple. For an incremental load, add a `WHERE` to the source query and `MERGE` the result.
- **Single machine:** fine for GB-scale. The demo uses one VM; jobs can also run on [other VMs](../infrastructure/multi-vm.md). A single query always runs on one.
- **Notebooks are OS processes:** privileges are enforced for SQL and the API, but Python code runs with the server's file access.
- **No TLS built in:** put it behind HTTPS (Caddy in `infrastructure/prod/multi-vm/master`) for anything beyond localhost.
