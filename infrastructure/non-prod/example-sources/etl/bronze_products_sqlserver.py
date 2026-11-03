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
