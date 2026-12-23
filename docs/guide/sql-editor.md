# SQL editor

**SQL Editor** in the menu is for quick questions about your tables. For work that you keep, write a [notebook](notebooks.md).

![The SQL editor](../images/ui-sql.png)

- **Ctrl+Enter** runs the selected text, or everything when nothing is selected. Several statements are separated by `;`, and each one has its own result.
- **Catalog** and **Schema** say where names without a full path are looked up.
- **Tabs** keep several queries open. Double-click a name to change it. A query from *Query history* or from a table opens in its own tab.
  Tabs are kept in this browser, not on the server.
- **Stop** ends a running query. You can go on in another tab while a query runs. A table that was being written keeps its old data; statements before it, separated by `;`, stay done.
- While you type, the editor suggests tables and their columns. After an error, the line it is about is red.
- **Search**, sort (click a column), **Copy** and **CSV** work on the rows that are shown. Raise **Limit** to get more, up to 10,000.
