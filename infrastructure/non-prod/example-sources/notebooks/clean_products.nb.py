# %% [markdown]
# # Clean products (Polars)
# Only active products; 'HOME' and 'home ' become 'Home'.

# %% [sql] raw_products
# SELECT * FROM raw.products

# %% [python]
import polars as pl

products = (
    raw_products.filter(pl.col("is_active").cast(pl.Boolean))
    .with_columns(
        pl.col("category").str.strip_chars().str.to_titlecase(),
        pl.col("unit_price").cast(pl.Float64),
    )
    .select("product_id", "sku", "name", "category", "unit_price")
    .sort("product_id")
)
products

# %% [sql]
# CREATE OR REPLACE TABLE silver.products AS SELECT * FROM products
