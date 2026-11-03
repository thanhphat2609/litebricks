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
