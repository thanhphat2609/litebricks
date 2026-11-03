import litebricks as lb

# GOLD: revenue per country and category, joining all three sources
# (orders: MySQL, customers: PostgreSQL, products: SQL Server).
df = lb.sql("""
    SELECT c.country,
           p.category,
           count(DISTINCT o.customer_id)             AS customers,
           count(*)                                  AS orders,
           round(sum(o.quantity * p.unit_price), 2)  AS revenue
    FROM main.silver.orders o
    JOIN main.silver.customers c USING (customer_id)
    JOIN main.silver.products p USING (product_id)
    WHERE o.status IN ('completed', 'shipped')
    GROUP BY c.country, p.category
    ORDER BY revenue DESC
""")
print("gold revenue_by_country:", df.height, "rows; revenue", round(df["revenue"].sum(), 2))
lb.write_table(df, "main.gold.revenue_by_country", mode="overwrite")
