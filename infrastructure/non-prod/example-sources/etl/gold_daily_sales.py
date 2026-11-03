import litebricks as lb

# GOLD: business-ready daily sales per product category. Orders come from MySQL, prices from SQL Server.
# Only completed and shipped orders count as revenue.
df = lb.sql("""
    SELECT o.order_date,
           p.category,
           count(*)                                  AS orders,
           sum(o.quantity)                           AS units,
           round(sum(o.quantity * p.unit_price), 2)  AS revenue
    FROM main.silver.orders o
    JOIN main.silver.products p USING (product_id)
    WHERE o.status IN ('completed', 'shipped')
    GROUP BY o.order_date, p.category
    ORDER BY o.order_date, p.category
""")
print("gold daily_sales:", df.height, "rows; revenue", round(df["revenue"].sum(), 2))
lb.write_table(df, "main.gold.daily_sales", mode="overwrite")
