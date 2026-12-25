# %% [markdown]
# # Load products from SQL Server

# %% [sql erp_sqlserver] products
# SELECT product_id, sku, name, category, unit_price, is_active FROM dbo.products

# %% [sql]
# CREATE OR REPLACE TABLE raw.products AS SELECT * FROM products
