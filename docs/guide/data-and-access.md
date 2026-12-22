# Data and access

## My workspace, my database

Every user gets two things at the first sign-in, without an admin:

- a **code folder** `Users/<name>/` that only they (and admins) can open;
- a **database**: a catalog named after them with the schemas `raw`, `silver` and `gold`. They own it. Nobody else (except admins) sees it.
  If the name is taken it becomes `<name>_2`; an SQL keyword gets `_db` (`select` → `select_db`).

## Share

**Catalog > a catalog, schema or table > Permissions > Share.** That grants `USE CATALOG`, `USE SCHEMA` and `SELECT` in one step. SQL `GRANT` works too.
Shared data appears under **Shared with me**. New users have no access to `main` until an admin shares it.

## Lineage and history

**Lineage** draws where a table comes from and what uses it. **History** lists its versions: read an old one with `VERSION AS OF`, go back with `RESTORE TABLE`.

![Lineage of a table](../images/ui-lineage.png)

## Connect another database

Create a connection in **Connections**, or in SQL:

```sql
CREATE CONNECTION sales_mysql TYPE mysql OPTIONS (host '...', database '...', user '...', password '...')
```

Then choose it in a SQL cell's *Run in* list. Using a connection needs `USE CONNECTION`; creating one needs `CREATE CONNECTION`.
Passwords are encrypted, never shown again, and hidden in the query history.

CI reads from real MySQL, PostgreSQL and SQL Server databases. Reading in parallel parts, writing back to a source, and passwords with special characters are tested **only with SQLite**.

## Sign in

- **Demo:** email, `LITEBRICKS_AUTH_MODE=email`. A new Gmail address is asked "What should we call you?" once; `Thanh Phat` becomes `thanh_phat`. Names are unique, and dots and `+tags` in the address are ignored.
  **The address is not checked**, so anyone who types the admin's address becomes admin. Use it only for a private demo.
- **Everywhere else:** access tokens. The admin's first token is in `<home>/admin_token`; `litebricks token --user admin` makes another.
- **Google Sign-In** comes with milestone 5.
