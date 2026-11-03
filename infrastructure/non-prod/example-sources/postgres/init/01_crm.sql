-- PostgreSQL "crm": the CRM's customers, kept as a change log, so a customer can appear more than once
-- (one row per change). 300 customers, plus a second, later version for every third one.
-- Messy on purpose: names in mixed case with stray spaces, e-mail in mixed case, country codes in mixed case,
-- and a few customers without an e-mail.
CREATE TABLE customers (
  change_id   SERIAL PRIMARY KEY,
  customer_id INT NOT NULL,
  full_name   TEXT NOT NULL,
  email       TEXT,
  country     TEXT,
  segment     TEXT,
  updated_at  TIMESTAMP NOT NULL
);

INSERT INTO customers (customer_id, full_name, email, country, segment, updated_at)
SELECT n,
       CASE n % 4
         WHEN 0 THEN upper(base)
         WHEN 1 THEN lower(base)
         ELSE '  ' || base || ' '
       END,
       CASE WHEN n % 17 = 0 THEN NULL
            ELSE CASE WHEN n % 3 = 0 THEN ' ' ELSE '' END || 'User' || n || '@Example.COM' END,
       (ARRAY['VN', 'us', 'SG', ' JP', 'de', 'VN', 'US'])[1 + n % 7],
       (ARRAY['consumer', 'smb', 'enterprise'])[1 + n % 3],
       TIMESTAMP '2024-01-01' + (n % 100) * INTERVAL '1 day'
FROM (
  SELECT n,
         (ARRAY['Anna', 'Binh', 'Chi', 'Dung', 'Emma', 'Farid', 'Gita'])[1 + n % 7] || ' ' ||
         (ARRAY['Nguyen', 'Tran', 'Smith', 'Tanaka', 'Muller', 'Tan'])[1 + n % 6] AS base
  FROM generate_series(1, 300) AS n
) s;

-- later version of every third customer: moved to another segment
INSERT INTO customers (customer_id, full_name, email, country, segment, updated_at)
SELECT customer_id, full_name, email, country,
       (ARRAY['enterprise', 'consumer', 'smb'])[1 + customer_id % 3],
       updated_at + INTERVAL '150 days'
FROM customers
WHERE customer_id % 3 = 0;
