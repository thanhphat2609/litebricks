# %% [markdown]
# # Revenue per country and category
# Joins all three sources: orders (MySQL), customers (PostgreSQL) and products (SQL Server).

# %% [sql]
# CREATE OR REPLACE TABLE gold.revenue_by_country AS
# SELECT c.country,
#        p.category,
#        count(DISTINCT o.customer_id)             AS customers,
#        count(*)                                  AS orders,
#        round(sum(o.quantity * p.unit_price), 2)  AS revenue
# FROM silver.orders o
# JOIN silver.customers c USING (customer_id)
# JOIN silver.products p USING (product_id)
# WHERE o.status IN ('completed', 'shipped')
# GROUP BY c.country, p.category

# %% [sql]
# SELECT * FROM gold.revenue_by_country ORDER BY revenue DESC LIMIT 10
