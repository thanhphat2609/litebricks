# %% [markdown]
# # Clean customers (Polars)
# Keep the latest version of each customer, and tidy names, e-mails and countries.

# %% [sql] changes
# SELECT * FROM raw.customers

# %% [python]
import polars as pl

customers = (
    changes.sort("updated_at")
    .unique(subset="customer_id", keep="last", maintain_order=True)
    .with_columns(
        pl.col("full_name").str.strip_chars().str.to_titlecase(),
        pl.col("email").str.strip_chars().str.to_lowercase(),
        pl.col("country").str.strip_chars().str.to_uppercase(),
    )
    .select("customer_id", "full_name", "email", "country", "segment", "updated_at")
    .sort("customer_id")
)
customers

# %% [sql]
# CREATE OR REPLACE TABLE silver.customers AS SELECT * FROM customers
