# %% [markdown]
# # Load customers from PostgreSQL
# This is the change log of the CRM: a customer can appear several times.

# %% [sql crm_postgres] customers
# SELECT change_id, customer_id, full_name, email, country, segment, updated_at FROM customers

# %% [sql]
# CREATE OR REPLACE TABLE raw.customers AS SELECT * FROM customers
