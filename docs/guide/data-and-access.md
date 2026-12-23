# Data and access

## My workspace, my database

Every user gets two things at the first sign-in, without an admin:

- a **code folder** `Users/<name>/` that only they (and admins) can open;
- a **database**: a catalog named after them with the schemas `raw`, `silver` and `gold`. They own it. Nobody else (except admins) sees it.
  If the name is taken it becomes `<name>_2`; an SQL keyword gets `_db` (`select` → `select_db`).

## Share

**Catalog > a catalog, schema or table > Permissions > Share.** That grants `USE CATALOG`, `USE SCHEMA` and `SELECT` in one step. SQL `GRANT` works too.
To share with several people, use a group: an admin makes it in **Admin > Users & audit**, and adds people or other groups with **Change members**. Then share with the group. Who leaves the group loses what was shared only with it.
Shared data appears under **Shared with me**. New users have no access to `main` until an admin shares it.

## Lineage and history

**Lineage** draws where a table comes from and what uses it. **History** lists its versions: read an old one with `VERSION AS OF`, go back with `RESTORE TABLE`.

![Lineage of a table](../images/ui-lineage.png)

## Many small files

Each `INSERT` adds a file, and hundreds of small files make a table slow to read. LiteBricks joins them **by itself** after a write that leaves 50 too many.
To do it now: **Catalog > a table > Details > Join small files**, or `OPTIMIZE my_table` in SQL. Readers and writers do not wait for it.

The old files stay, because old versions of the table need them. `VACUUM my_table` deletes the ones that no version of the last 7 days uses.

## Connect another database

Create a connection in **Connections**, or in SQL:

```sql
CREATE CONNECTION sales_mysql TYPE mysql OPTIONS (host '...', database '...', user '...', password '...')
```

Then choose it in a SQL cell's *Run in* list. Using a connection needs `USE CONNECTION`; creating one needs `CREATE CONNECTION`.
Passwords are encrypted, never shown again, and hidden in the query history.

CI reads from real MySQL, PostgreSQL and SQL Server databases. Reading in parallel parts, writing back to a source, and passwords with special characters are tested **only with SQLite**.

## Sign in

- **Google:** `LITEBRICKS_AUTH_MODE=google`. Google checks the address, and only people on your list may come in. See [Sign-in](../operations/sign-in.md).
- **Demo:** email, `LITEBRICKS_AUTH_MODE=email`. **The address is not checked**, so anyone who types the admin's address becomes admin. Use it only for a private demo.
- **Access tokens** always work. The admin's first token is in `<home>/admin_token`; `litebricks token --user admin` makes another.

A new person is asked "What should we call you?" once; `Thanh Phat` becomes `thanh_phat`. Names are unique, and dots and `+tags` in a Gmail address are ignored.
