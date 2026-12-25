# %% [markdown]
# # Daily sales per category
# Orders come from MySQL, prices from SQL Server. Only completed and shipped orders count.

# %% [sql]
# CREATE OR REPLACE TABLE gold.daily_sales AS
# SELECT o.order_date,
#        p.category,
#        count(*)                                  AS orders,
#        sum(o.quantity)                           AS units,
#        round(sum(o.quantity * p.unit_price), 2)  AS revenue
# FROM silver.orders o
# JOIN silver.products p USING (product_id)
# WHERE o.status IN ('completed', 'shipped')
# GROUP BY o.order_date, p.category

# %% [sql]
# SELECT * FROM gold.daily_sales ORDER BY revenue DESC LIMIT 10

# %% [check] no_negative_revenue
# SELECT * FROM gold.daily_sales WHERE revenue < 0
