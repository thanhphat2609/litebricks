# %% [markdown]
# # Load orders from MySQL
# The rows are copied as they are. Each day gets its own folder of Parquet files.

# %% [sql shop_mysql] orders
# SELECT order_id, customer_id, product_id, quantity, status, order_ts FROM orders

# %% [sql]
# CREATE VOLUME IF NOT EXISTS raw.files;
# COPY (SELECT *, current_date AS ingestion_date FROM orders)
#   TO '/Volumes/demo/raw/files/orders' (FORMAT parquet, PARTITION_BY (ingestion_date), OVERWRITE_OR_IGNORE true)

# %% [sql]
# CREATE OR REPLACE TABLE raw.orders AS
# SELECT * FROM read_parquet('/Volumes/demo/raw/files/orders/*/*.parquet', hive_partitioning = true)
