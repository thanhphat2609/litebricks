"""Small copies of the demo's source databases, as SQLite statements (used by test_demo.py and the browser test)."""

SOURCES = {
    "shop_mysql": [
        "CREATE TABLE orders (order_id INT, customer_id INT, product_id INT, quantity INT, status TEXT,"
        " order_ts TIMESTAMP)",
        "INSERT INTO orders VALUES (1,1,1,2,'Shipped ','2024-01-01 10:00:00'),"
        " (2,2,1,1,'COMPLETED','2024-01-02 10:00:00'),"
        " (3,1,2,5,'cancelled','2024-01-02 11:00:00'), (4,1,2,0,'shipped','2024-01-02 11:00:00')",
    ],
    "crm_postgres": [
        "CREATE TABLE customers (change_id INT, customer_id INT, full_name TEXT, email TEXT, country TEXT,"
        " segment TEXT, updated_at TIMESTAMP)",
        "INSERT INTO customers VALUES (1,1,' ann lee ','A@X.com','vn','b2c','2024-01-01 00:00:00'),"
        " (2,1,'ANN LEE','a@x.com ','sg','b2c','2024-02-01 00:00:00'),"
        " (3,2,'bo','B@x.com','vn','b2b','2024-01-01 00:00:00')",
    ],
    "erp_sqlserver": [
        "CREATE TABLE products (product_id INT, sku TEXT, name TEXT, category TEXT, unit_price REAL, is_active INT)",
        "INSERT INTO products VALUES (1,'a','A','HOME',10.0,1), (2,'b','B','home ',5.0,1), (3,'c','C','Toys',1.0,0)",
    ],
}
