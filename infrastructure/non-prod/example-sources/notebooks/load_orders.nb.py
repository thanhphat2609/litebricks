# %% [markdown]
# # Load orders from MySQL
# The rows are copied as they are, to one Parquet file per day. Running a day again replaces its file.

# %% [sql shop_mysql] orders
# SELECT order_id, customer_id, product_id, quantity, status, order_ts FROM orders

# %% [sql]
# CREATE VOLUME IF NOT EXISTS raw.files;
# COPY orders TO '/Volumes/demo/raw/files/orders/ingestion_date=:run_date/orders.parquet' (FORMAT parquet)

# %% [sql]
# CREATE OR REPLACE TABLE raw.orders AS
# SELECT * FROM read_parquet('/Volumes/demo/raw/files/orders/*/*.parquet', hive_partitioning = true)
