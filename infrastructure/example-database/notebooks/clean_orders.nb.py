# %% [markdown]
# # Clean orders (SQL)
# - one row per order: the newest load wins
# - 'Shipped ' and 'SHIPPED' become 'shipped'
# - new and changed orders are merged into the table, so running this twice is safe

# %% [sql] orders
# SELECT order_id, customer_id, product_id, quantity,
#        lower(trim(status)) AS status,
#        order_ts,
#        CAST(order_ts AS DATE) AS order_date
# FROM raw.orders
# WHERE quantity > 0
# QUALIFY row_number() OVER (PARTITION BY order_id ORDER BY ingestion_date DESC) = 1

# %% [sql]
# CREATE TABLE IF NOT EXISTS silver.orders AS SELECT * FROM orders LIMIT 0;
# MERGE INTO silver.orders AS t USING orders AS s ON t.order_id = s.order_id
#   WHEN MATCHED THEN UPDATE SET *
#   WHEN NOT MATCHED THEN INSERT *

# %% [check] every_order_has_a_date_and_quantity
# SELECT * FROM silver.orders WHERE order_date IS NULL OR quantity <= 0
