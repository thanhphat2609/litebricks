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
