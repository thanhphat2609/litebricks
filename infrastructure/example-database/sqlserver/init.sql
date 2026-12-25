-- SQL Server "erp": the product master. Loaded by the sqlserver-init container; safe to run again.
-- 40 products. Messy on purpose: category in mixed case, some with a trailing space. Also creates the read-only
-- login `lb` (password from the sqlcmd variable LB_PASSWORD) that LiteBricks connects with.
IF DB_ID('erp') IS NULL CREATE DATABASE erp;
GO
USE erp;
GO
IF OBJECT_ID('dbo.products') IS NULL
BEGIN
  CREATE TABLE dbo.products (
    product_id INT PRIMARY KEY,
    sku        VARCHAR(20) NOT NULL,
    name       VARCHAR(100) NOT NULL,
    category   VARCHAR(50) NOT NULL,
    unit_price DECIMAL(10, 2) NOT NULL,
    is_active  BIT NOT NULL
  );
  INSERT INTO dbo.products (product_id, sku, name, category, unit_price, is_active)
  SELECT n,
         CONCAT('SKU-', RIGHT(CONCAT('000', n), 3)),
         CONCAT('Product ', n),
         CHOOSE(1 + n % 6, 'Electronics', 'electronics ', 'HOME', 'Home', 'Toys', 'books'),
         CAST(5 + ((n * 7919) % 49500) / 100.0 AS DECIMAL(10, 2)),
         CASE WHEN n % 13 = 0 THEN 0 ELSE 1 END
  FROM (SELECT TOP 40 ROW_NUMBER() OVER (ORDER BY object_id) AS n FROM sys.all_objects) AS t;
END
GO
IF SUSER_ID('lb') IS NULL CREATE LOGIN lb WITH PASSWORD = '$(LB_PASSWORD)', CHECK_POLICY = OFF;
GO
IF USER_ID('lb') IS NULL CREATE USER lb FOR LOGIN lb;
GO
ALTER ROLE db_datareader ADD MEMBER lb;
GO
