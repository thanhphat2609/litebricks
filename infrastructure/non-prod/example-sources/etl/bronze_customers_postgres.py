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
