# Demo runbook: three databases to a lakehouse

The story: a small shop keeps **orders in MySQL**, **customers in PostgreSQL** and the **product catalogue in SQL Server**.
We connect to all three, land the raw data (bronze), clean it (silver) and build business tables across the three systems (gold),
as one scheduled job, all from the LiteBricks UI with plain Python files.

```
MySQL shop.orders ──────────┐   bronze_orders    -> silver_orders ──────┬─> gold_daily_sales
PostgreSQL crm.customers ───┼─> bronze_customers -> silver_customers ───┤
SQL Server erp.products ────┘   bronze_products  -> silver_products ────┴─> gold_revenue_by_country
```

**Status of this runbook.** The ETL scripts were run end to end against SQLite stand-ins with the same data shape (cleaning and
joins verified). CI runs the whole path (Part B steps 1 to 8) against real MySQL, PostgreSQL and SQL Server containers with
`example-sources/verify.py`. Docker Desktop on Windows and your own machine are the one thing nobody has run yet, so rehearse Part A once.

## Part A. Set up (do this the day before; about 15 minutes, mostly image downloads)

| # | Step | Command (PowerShell) | You should see |
|---|---|---|---|
| 1 | Prerequisites | Docker Desktop running with at least 6 GB RAM (SQL Server alone needs 2 GB); ports 8000 free | `docker version` prints client and server |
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

**Optional rehearsal that does the whole of Part B by script** (from the repo root): `python infrastructure\non-prod\example-sources\verify.py run --token <token>`.
It leaves the connections, tables and job behind, so before the real demo reset LiteBricks with `docker compose down -v` in `infrastructure\non-prod`, then
`docker compose up -d` and fetch the new token (the source databases can keep running).

If port 8000 is taken set `LB_PORT=8080` in `non-prod\.env`. If a database does not come up, `docker compose logs <service>` in `example-sources`.

## Part B. Happy path (about 15 minutes)

| Time | Step | Message |
|---|---|---|
| 0:00 | Intro: architecture diagram in the README | One process: UI, API, DuckDB, Polars, Delta. Databricks concepts, no cluster, no JVM |
| 1:00 | 1. Create the three connections | Credentials are encrypted and never shown again |
| 3:00 | 2. Create the bronze, silver and gold schemas | Medallion layers are just schemas in the catalog |
| 4:00 | 3. Write bronze (3 files) | Raw copy of each source, plus audit columns |
| 6:00 | 4. Write silver (3 files) | Cleaning, de-duplication, typing; SQL or Polars, your choice |
| 9:00 | 5. Write gold (2 files) | Business tables that join the three systems |
| 11:00 | 6. Create the job and run it | A DAG: the three bronze tasks run in parallel |
| 13:00 | 7. Explore the results | Bronze versus silver, gold, history and time travel |
| 15:00 | 8. Lineage | Where did this number come from? |

### 1. Create the connections

Open **SQL Editor**, catalog `main`, and run each statement (select one and press Ctrl+Enter), or use the **Connections** page (Create connection) with the same values.
The host names are the container names on the Docker network, and the ports are the databases' normal ports.

```sql
CREATE CONNECTION shop_mysql TYPE mysql OPTIONS (host 'mysql', port '3306', database 'shop', user 'lb', password 'lb_pw');
CREATE CONNECTION crm_postgres TYPE postgres OPTIONS (host 'postgres', port '5432', database 'crm', user 'lb', password 'lb_pw');
CREATE CONNECTION erp_sqlserver TYPE sqlserver OPTIONS (host 'sqlserver', port '1433', database 'erp', user 'lb', password 'Lb_Str0ng_Pw1', trust_server_certificate 'true');
```

Then on the **Connections** page select each connection and press **Test connection**: all three must say *Connection successful*.
(`trust_server_certificate` is needed because the SQL Server container uses a self-signed certificate.)
Point out in **Query history** that the passwords are masked.

### 2. Create the schemas

```sql
CREATE SCHEMA IF NOT EXISTS main.bronze;
CREATE SCHEMA IF NOT EXISTS main.silver;
CREATE SCHEMA IF NOT EXISTS main.gold;
```

### 3. Bronze: land the raw data

Open **Workspace**, create the folder `etl`, then a new file for each script below (New file, path `etl/<name>.py`, paste, save).
A job script is plain Python: `lb.read_sql("<connection>", "<query>")` runs the query **on the source database** and returns a Polars DataFrame,
and `lb.write_table(df, "<catalog>.<schema>.<table>")` writes a Delta table.

`etl/bronze_orders_mysql.py`

```python
from datetime import datetime, timezone

import polars as pl

import litebricks as lb

# BRONZE: copy the source rows as they are and add two audit columns. No cleaning here.
df = lb.read_sql(
    "shop_mysql",
    "SELECT order_id, customer_id, product_id, quantity, status, order_ts FROM orders",
)
df = df.with_columns(
    pl.lit(datetime.now(timezone.utc)).alias("_ingested_at"),
    pl.lit("mysql.shop.orders").alias("_source"),
)
print("bronze orders:", df.height, "rows")
lb.write_table(df, "main.bronze.shop_orders", mode="overwrite")
```

`etl/bronze_customers_postgres.py`

```python
from datetime import datetime, timezone

import polars as pl

import litebricks as lb

# BRONZE: the CRM's change log as it is (a customer can appear several times).
df = lb.read_sql(
    "crm_postgres",
    "SELECT change_id, customer_id, full_name, email, country, segment, updated_at FROM customers",
)
df = df.with_columns(
    pl.lit(datetime.now(timezone.utc)).alias("_ingested_at"),
    pl.lit("postgres.crm.customers").alias("_source"),
)
print("bronze customers:", df.height, "rows")
lb.write_table(df, "main.bronze.crm_customers", mode="overwrite")
```

`etl/bronze_products_sqlserver.py`

```python
from datetime import datetime, timezone

import polars as pl

import litebricks as lb

# BRONZE: the ERP product master as it is.
df = lb.read_sql(
    "erp_sqlserver",
    "SELECT product_id, sku, name, category, unit_price, is_active FROM dbo.products",
)
df = df.with_columns(
    pl.lit(datetime.now(timezone.utc)).alias("_ingested_at"),
    pl.lit("sqlserver.erp.products").alias("_source"),
)
print("bronze products:", df.height, "rows")
lb.write_table(df, "main.bronze.erp_products", mode="overwrite")
```

### 4. Silver: clean and conform

`silver_orders` is written in SQL (DuckDB), the other two in Polars: both styles work in the same job.

`etl/silver_orders.py`

```python
import litebricks as lb

# SILVER (SQL style): clean and type the orders.
#   - one row per order_id (the latest ingested copy wins)
#   - status trimmed and lower-cased ('Shipped ' and 'SHIPPED' become 'shipped')
#   - an order_date column for reporting
#   - rows with a non-positive quantity are dropped
df = lb.sql("""
    SELECT order_id, customer_id, product_id, quantity,
           lower(trim(status)) AS status,
           order_ts,
           CAST(order_ts AS DATE) AS order_date
    FROM main.bronze.shop_orders
    WHERE quantity > 0
    QUALIFY row_number() OVER (PARTITION BY order_id ORDER BY _ingested_at DESC) = 1
""")
print("silver orders:", df.height, "rows")
lb.write_table(df, "main.silver.orders", mode="overwrite")
```

`etl/silver_customers.py`

```python
import polars as pl

import litebricks as lb

# SILVER (Polars style): one clean row per customer.
#   - keep only the latest version of each customer (the CRM is a change log)
#   - names in Title Case, e-mail lower-case, country upper-case, no stray spaces
df = (
    lb.read_table("main.bronze.crm_customers")
    .sort("updated_at")
    .unique(subset="customer_id", keep="last", maintain_order=True)
    .with_columns(
        pl.col("full_name").str.strip_chars().str.to_titlecase(),
        pl.col("email").str.strip_chars().str.to_lowercase(),
        pl.col("country").str.strip_chars().str.to_uppercase(),
    )
    .select("customer_id", "full_name", "email", "country", "segment", "updated_at")
    .sort("customer_id")
)
print("silver customers:", df.height, "rows;", df["email"].null_count(), "without e-mail")
lb.write_table(df, "main.silver.customers", mode="overwrite")
```

`etl/silver_products.py`

```python
import polars as pl

import litebricks as lb

# SILVER (Polars style): a clean product dimension.
#   - category trimmed and in Title Case ('HOME', 'Home' and 'home ' become 'Home')
#   - price as a plain float, only active products
df = (
    lb.read_table("main.bronze.erp_products")
    .filter(pl.col("is_active"))
    .with_columns(
        pl.col("category").str.strip_chars().str.to_titlecase(),
        pl.col("unit_price").cast(pl.Float64),
    )
    .select("product_id", "sku", "name", "category", "unit_price")
    .sort("product_id")
)
print("silver products:", df.height, "rows;", df["category"].n_unique(), "categories")
lb.write_table(df, "main.silver.products", mode="overwrite")
```

### 5. Gold: business tables across the three systems

`etl/gold_daily_sales.py`

```python
import litebricks as lb

# GOLD: business-ready daily sales per product category. Orders come from MySQL, prices from SQL Server.
# Only completed and shipped orders count as revenue.
df = lb.sql("""
    SELECT o.order_date,
           p.category,
           count(*)                                  AS orders,
           sum(o.quantity)                           AS units,
           round(sum(o.quantity * p.unit_price), 2)  AS revenue
    FROM main.silver.orders o
    JOIN main.silver.products p USING (product_id)
    WHERE o.status IN ('completed', 'shipped')
    GROUP BY o.order_date, p.category
    ORDER BY o.order_date, p.category
""")
print("gold daily_sales:", df.height, "rows; revenue", round(df["revenue"].sum(), 2))
lb.write_table(df, "main.gold.daily_sales", mode="overwrite")
```

`etl/gold_revenue_by_country.py`

```python
import litebricks as lb

# GOLD: revenue per country and category, joining all three sources
# (orders: MySQL, customers: PostgreSQL, products: SQL Server).
df = lb.sql("""
    SELECT c.country,
           p.category,
           count(DISTINCT o.customer_id)             AS customers,
           count(*)                                  AS orders,
           round(sum(o.quantity * p.unit_price), 2)  AS revenue
    FROM main.silver.orders o
    JOIN main.silver.customers c USING (customer_id)
    JOIN main.silver.products p USING (product_id)
    WHERE o.status IN ('completed', 'shipped')
    GROUP BY c.country, p.category
    ORDER BY revenue DESC
""")
print("gold revenue_by_country:", df.height, "rows; revenue", round(df["revenue"].sum(), 2))
lb.write_table(df, "main.gold.revenue_by_country", mode="overwrite")
```

### 6. Create the job and run it

The pipeline is a YAML file in the workspace: the file is the source of truth for the job. In **Workspace** create the file `jobs/lakehouse_demo.yaml`, paste this, press **Validate**
(it says *YAML is valid*) and then **Sync as job**:

```yaml
name: lakehouse_demo
description: Bronze -> silver -> gold from MySQL, PostgreSQL and SQL Server
tasks:
  - key: bronze_orders
    file: etl/bronze_orders_mysql.py
  - key: bronze_customers
    file: etl/bronze_customers_postgres.py
  - key: bronze_products
    file: etl/bronze_products_sqlserver.py
  - key: silver_orders
    file: etl/silver_orders.py
    depends_on: [bronze_orders]
  - key: silver_customers
    file: etl/silver_customers.py
    depends_on: [bronze_customers]
  - key: silver_products
    file: etl/silver_products.py
    depends_on: [bronze_products]
  - key: gold_daily_sales
    file: etl/gold_daily_sales.py
    depends_on: [silver_orders, silver_products]
  - key: gold_revenue_by_country
    file: etl/gold_revenue_by_country.py
    depends_on: [silver_orders, silver_customers, silver_products]
```

Press **open job** (or go to **Jobs & Pipelines**): the job says *Defined by `jobs/lakehouse_demo.yaml`* and its **Edit** button is disabled, because the file is edited instead
(change the file, press **Sync as job** again, the same job is updated). A typo such as `depend_on` is rejected with a clear message instead of being ignored.
Shortcut instead of typing it (from the repo root, `$T` = an admin token; `litebricks token --user admin` or `/data/admin_token` in the container):

```powershell
$T = "lbt_..."
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/2.1/jobs -Headers @{Authorization = "Bearer $T"} -ContentType "application/json" -InFile infrastructure\non-prod\example-sources\etl\job.json
```
(That creates the same job by hand, without a YAML file; `verify.py` uses the YAML.)

Press **Run now** and open the run. The three bronze tasks run at the same time, then silver, then gold. Click a task to show its log, for example
`bronze orders: 5000 rows`, `silver customers: 300 rows; 17 without e-mail`.

### 7. Explore the results

In the **SQL Editor** (catalog `main`):

```sql
-- the mess in bronze (7 spellings of 4 statuses) versus the clean silver
SELECT status, count(*) AS n FROM main.bronze.shop_orders GROUP BY status ORDER BY n DESC;
SELECT status, count(*) AS n FROM main.silver.orders GROUP BY status ORDER BY n DESC;

-- 400 CRM rows became 300 customers (latest version of each)
SELECT count(*) AS change_rows, count(DISTINCT customer_id) AS customers FROM main.bronze.crm_customers;
SELECT * FROM main.silver.customers ORDER BY customer_id LIMIT 5;

-- gold
SELECT * FROM main.gold.revenue_by_country ORDER BY revenue DESC LIMIT 10;
SELECT order_date, category, orders, units, revenue FROM main.gold.daily_sales ORDER BY revenue DESC LIMIT 10;

-- Delta history and time travel (run the job a second time first to get version 1)
DESCRIBE HISTORY main.gold.daily_sales;
SELECT count(*) FROM main.gold.daily_sales VERSION AS OF 0;
```

### 8. Lineage

**Catalog Explorer** > `main` > `gold` > `revenue_by_country` > **Lineage**: gold comes from the three silver tables and each silver from its bronze table, and each bronze table
from its source database (`connection:shop_mysql`, `connection:crm_postgres`, `connection:erp_sqlserver`). Lineage is recorded automatically from what the scripts read and write.

Then **Admin > Lineage** (admin only) answers *how was this pipeline run*: for each run, the YAML version and script versions it used, the node (worker) that ran each task, what each task read
(source databases show as *external database*) and wrote, and a link to its log. With one container the node is the container's host name.

## Part C. Optional extras (not part of the CI check, rehearse first)

- **Change the source and re-run.** Add an order in MySQL, run the job again, and silver goes from 5000 to 5001 orders (bronze is a full refresh each run):
  `docker compose exec mysql mysql -ulb -plb_pw shop -e "INSERT INTO orders VALUES (5001, 1, 1, 2, 'completed', NOW())"` (from `example-sources`).
- **Schedule it.** In the job, add a cron schedule (for example `0 2 * * *`) and leave it paused, or resume it to show the scheduler.
- **Permissions.** Create a user with `POST /api/2.0/users` and `POST /api/2.0/tokens` (admin token), sign in as that user: `SELECT * FROM main.gold.daily_sales` fails with
  *does not have USE CATALOG*. As admin run `GRANT USE CATALOG ON CATALOG main TO analyst; GRANT USE SCHEMA ON SCHEMA main.gold TO analyst; GRANT SELECT ON TABLE main.gold.daily_sales TO analyst;`
  and it works, while `main.bronze.shop_orders` is still denied. Handing out only the gold schema is the point of the medallion layout.
- **Write back to a source.** In a script, `lb.connection("shop_mysql").write(df, "some_table", if_exists="replace")` writes a DataFrame to the source database.

## If something fails live

| Symptom | Fix |
|---|---|
| Test connection fails for one database | `docker compose ps -a` in `example-sources`; the container must be `healthy` (SQL Server takes up to a minute); `docker compose logs <service>` |
| `network litebricks-net ... could not be found` when starting the sources | Start LiteBricks first (Part A step 2) |
| A task fails | Open the run, click the task, read the log. Fix the file in the Workspace and **Run now** again (everything is re-runnable, tables are overwritten) |
| `CREATE CONNECTION` says it already exists | `DROP CONNECTION shop_mysql;` and create it again |
| LiteBricks is stuck, or says it cannot reach Azure storage | `docker compose restart azurite litebricks` in `non-prod` (`docker compose ps` must show `azurite` running) |
| Full reset | `docker compose down -v` in `non-prod` (LiteBricks data) and/or in `example-sources` (the databases), then Part A |

## What to say if asked

- **Not Spark:** DuckDB runs SQL, Polars does DataFrames; there is no PySpark API and no `MERGE INTO` yet (a clear error is returned).
- **Bronze is a full refresh** here to keep the demo simple. An incremental load is a code change: read with a `WHERE updated_at > <last value>` and `mode="append"`.
- **Single node:** fine for GB-scale. The queue / worker-VM scale-out is designed (PLAN.md P11, `infrastructure/docs/multi-vm-setup.md`) but **not built**.
- **Jobs are OS processes:** privileges are enforced for SQL and the API, but a job script runs with the server's file access.
- **No TLS built in:** put it behind HTTPS (Caddy in `infrastructure/prod/multi-vm/master`) for anything beyond localhost.
