import litebricks as lb

# SILVER (SQL style): clean and type the orders.
#   - one row per order_id (the latest ingested copy wins)
#   - status trimmed and lower-cased ('Shipped ' and 'SHIPPED' become 'shipped')
#   - an order_date column for reporting
#   - rows with a non-positive quantity are dropped
df = lb.sql("""
    SELECT order_id, customer_id, product_id, quantity,
           lower(trim(status)) AS status,
           order_ts,
           CAST(order_ts AS DATE) AS order_date
    FROM main.bronze.shop_orders
    WHERE quantity > 0
    QUALIFY row_number() OVER (PARTITION BY order_id ORDER BY _ingested_at DESC) = 1
""")
print("silver orders:", df.height, "rows")
lb.write_table(df, "main.silver.orders", mode="overwrite")
