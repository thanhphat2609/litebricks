-- MySQL "shop": the web shop's orders. Runs once, on the first start of an empty data volume.
-- 5000 orders in 2024 for customers 1..300 and products 1..40. Messy on purpose: status comes in mixed case,
-- some with a trailing space, and about a fifth of the orders are cancelled or still pending.
USE shop;

CREATE TABLE orders (
  order_id    INT PRIMARY KEY,
  customer_id INT NOT NULL,
  product_id  INT NOT NULL,
  quantity    INT NOT NULL,
  status      VARCHAR(20) NOT NULL,
  order_ts    DATETIME NOT NULL,
  INDEX idx_orders_customer (customer_id)
);

SET SESSION cte_max_recursion_depth = 10000;

INSERT INTO orders (order_id, customer_id, product_id, quantity, status, order_ts)
WITH RECURSIVE seq (n) AS (
  SELECT 1 UNION ALL SELECT n + 1 FROM seq WHERE n < 5000
)
SELECT n,
       1 + (n * 37) % 300,
       1 + (n * 11) % 40,
       1 + n % 5,
       ELT(1 + n % 10, 'completed', 'completed', 'completed', 'COMPLETED', 'shipped',
                       'Shipped ', 'shipped', 'cancelled', 'Cancelled', 'pending'),
       TIMESTAMP('2024-01-01 00:00:00') + INTERVAL ((n * 53) % 365) DAY + INTERVAL ((n * 7919) % 86400) SECOND
FROM seq;
