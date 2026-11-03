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
