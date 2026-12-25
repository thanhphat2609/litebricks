# Codemap

Where to find what. **Add a line when you add a file**: CI checks that every app file is here (`scripts/check_structure.py`).

## The repository

| Folder | What it is |
|---|---|
| `apps/api/` | the Python package `litebricks` (server, workers, engine) and its `tests/` |
| `apps/web/` | the web app (React, TypeScript, Vite) in `src/`, browser tests in `e2e/` |
| `docs/` | these pages; `docs/images/` comes from `make screenshots` |
| `infrastructure/` | Docker image, non-prod and prod files, the Azure resources, sizing scripts |
| `scripts/` | `check_structure.py` (CI), `benchmark.py` (speed and memory), `clean.ps1` (Windows clean-up) |
| `.github/workflows/` | `ci.yml` for every pull request, `azure-storage.yml` by hand |
| `.devcontainer/` | the Codespace |

## Server and engine: `apps/api/litebricks/`

### Top level

| File | What it does |
|---|---|
| `__main__.py` | The `litebricks` command: serve, worker, token, backup, restore, init |
| `backup.py` | `litebricks backup` and `restore`: the data folder as one file |
| `config.py` | Runtime configuration and on-disk layout |
| `errors.py` | Exception hierarchy. Each carries an HTTP status so the API layer can map it directly |
| `filestore.py` | File trees (workspace, run logs, volumes) on local disk or in Azure Blob, behind one small interface |
| `runtime.py` | Composition root: builds every service from a Settings object |
| `sdk.py` | The API job scripts use:  `import litebricks as lb` |
| `storage.py` | Where Delta table data lives: local disk (default) or Azure Blob Storage (`az://container/prefix`) |
| `values.py` | Values as JSON, for pages and logs |

### Server

| File | What it does |
|---|---|
| `api/app.py` | FastAPI application factory |
| `api/deps.py` | Who is calling (token), and access to the services |

### Routes

| File | What it does |
|---|---|
| `api/routers/files.py` | Files in volumes: list, download, upload and delete |
| `api/routers/jobs.py` | Jobs and their runs |
| `api/routers/notebooks.py` | Notebooks: open, save, run cells, stop, restart. The page asks for `state` while something runs |
| `api/routers/routing.py` | Which worker took which task; only for admins |
| `api/routers/sql.py` | SQL statements and the query history |
| `api/routers/system.py` | Health, the audit log, and what this server runs on |
| `api/routers/tables.py` | Tables and views: list, look at, compact, drop, history and lineage |
| `api/routers/uc.py` | Unity-Catalog-style endpoints: catalogs, schemas, volumes and permissions |
| `api/routers/upkeep.py` | What needs a person: failed runs, the alert channel, and the clean-up that waits for a yes |
| `api/routers/users.py` | Sign-in, users, groups and access tokens |
| `api/routers/workspace.py` | Workspace files: list, read, write, move and delete |

### Catalog: names, permissions, users

| File | What it does |
|---|---|
| `catalog/accounts.py` | Email sign-in (demo mode): one email address = one account; the display name becomes the storage name |
| `catalog/google.py` | Google Sign-In: to Google and back, and the checks of its answer |
| `catalog/containers.py` | Catalogs and schemas |
| `catalog/grants.py` | Who may do what: grants, sharing and owners |
| `catalog/models.py` | The records of the catalog as small data classes |
| `catalog/names.py` | Checks the names of people, groups and objects |
| `catalog/permissions.py` | Privilege model (Unity-Catalog style) |
| `catalog/personal.py` | Everyone's own database with `raw`, `silver` and `gold` |
| `catalog/principals.py` | Users, groups and access tokens |
| `catalog/service.py` | Joins the parts below into one object; lineage, audit, query history |
| `catalog/store.py` | The metastore as the rest of the code uses it: `query`, `execute`, `tx`, audit and lineage |
| `catalog/store_schema.py` | The tables of the catalog |
| `catalog/sqlite.py` | The metastore in SQLite, for one VM |
| `catalog/postgres.py` | The metastore in Postgres, for several VMs: translates the SQL, keeps connections, one writer at a time |
| `catalog/transfer.py` | Copies a metastore between Postgres and a SQLite file, for backup and restore |
| `catalog/tables.py` | The records of tables and views. Their data is read and written in `engine/tables.py` |
| `catalog/volumes.py` | Volumes: folders for files, reached as `/Volumes/<catalog>/<schema>/<volume>/...` |

### Connections to other databases

| File | What it does |
|---|---|
| `connections/client.py` | Talking to external databases: URI building, reads (ConnectorX -> Polars), writes/DDL (SQLAlchemy) |
| `connections/service.py` | Connection objects in the catalog: privileges, encrypted secrets, audit |

### Table data

| File | What it does |
|---|---|
| `engine/arrow.py` | Data types: brings Polars, Arrow and pandas data to the types that Delta can store |
| `engine/compaction.py` | Joins small files: `OPTIMIZE`, and by itself after a write that leaves too many; `VACUUM` |
| `engine/merge.py` | `MERGE INTO`: DuckDB computes the source, delta-rs applies it in one commit |
| `engine/stream.py` | A query result on its way into a table, batch by batch |
| `engine/tables.py` | Table data access: Polars / Arrow <-> Delta, with catalog permission checks and registration |
| `engine/volume_copy.py` | `COPY ... TO` a volume |

### SQL engine

| File | What it does |
|---|---|
| `engine/sql/binder.py` | Turns names into tables: resolves them, checks permissions, expands views, and finds volume paths |
| `engine/sql/catalog_commands.py` | SHOW, CREATE and DROP of catalogs, schemas, volumes and connections, and GRANT / REVOKE |
| `engine/sql/commands.py` | USE, DESCRIBE, OPTIMIZE, VACUUM and the other commands about one table |
| `engine/sql/ddl.py` | CREATE TABLE, CREATE VIEW and DROP |
| `engine/sql/dml.py` | INSERT, DELETE and UPDATE. MERGE is in `engine/merge.py` |
| `engine/sql/query.py` | Runs a checked query on DuckDB: a fresh, locked connection for each query, with a time limit |
| `engine/sql/results.py` | What a statement returns, and what is kept between statements and cells |
| `engine/sql/service.py` | Start here: runs a statement, chooses the part that handles it |
| `engine/sql/stop.py` | Stops a running statement when its user asks for it |
| `engine/sql/text.py` | Works on the SQL text: splits statements, hides secrets, and matches the Databricks-style commands |

### Jobs, queue and workers

| File | What it does |
|---|---|
| `jobs/checks.py` | Checks a job before it is saved: files, task graph, parameters and schedule |
| `jobs/definitions.py` | Create, change, list and delete jobs |
| `jobs/leases.py` | The worker's side of the queue: claim a task, keep it, report the result; and take back tasks of lost workers |
| `jobs/load.py` | How busy the queues are, and which tasks used the most memory (for the Compute page) |
| `jobs/logs.py` | The log of a task: a file on its machine, copied to Azure Blob so that every machine can show it |
| `jobs/memory.py` | The memory of a process and of the machine, from `/proc` |
| `jobs/pipeline.py` | Pipeline definitions as YAML files in the workspace (the source of truth for a job) |
| `jobs/process.py` | Starting and stopping the OS processes that run user code (job tasks and open notebooks) |
| `jobs/queue.py` | The task queue: every run's state lives in the metastore, so any process can move it forward |
| `jobs/queue_schema.py` | The tables, states and claims of the task queue |
| `jobs/routes.py` | One row for every time a worker takes a task, and the numbers for Admin > Routing |
| `jobs/runs.py` | Start, stop, repair and look at runs: state, logs, notebook outputs and lineage |
| `jobs/schema.py` | The tables of jobs, tasks and runs in the metastore |
| `jobs/service.py` | Joins the parts below into one object; the scheduler |
| `jobs/worker.py` | A worker: claims tasks from its queues and runs each attempt as an OS process |

### Notebooks

| File | What it does |
|---|---|
| `notebooks/format.py` | The notebook file: plain text in the `# %%` cell format, so it is easy to read and to compare in git |
| `notebooks/host.py` | Starts, watches and stops the processes of open notebooks (the queue `interactive`) |
| `notebooks/kernel.py` | The process of one open notebook: `python -m litebricks.notebooks.kernel <session id> <folder>` |
| `notebooks/output.py` | What a cell shows: printed text and tables, as messages for the page or as text for a task log |
| `notebooks/params.py` | Parameters in SQL cells: `WHERE day = :run_date`. In Python cells they are the dictionary `params` |
| `notebooks/runner.py` | Runs the cells of one notebook: SQL on DuckDB, Python with Polars, and both see each other's results by name |
| `notebooks/service.py` | Open notebooks. Each has its own Python process (a *session*) that keeps the variables between cells |

### Python cells

| File | What it does |
|---|---|
| `sandbox/child.py` | Runs the user's Python and keeps the variables; knows nothing about LiteBricks |
| `sandbox/client.py` | Our end of the pipe: starts the process or container, asks it to run cells and for frames |
| `sandbox/docker.py` | The `docker` commands: how a container is locked down, stopped and cleaned up |
| `sandbox/wire.py` | The messages: JSON, and frames as Arrow |

### Alerts and clean-up

| File | What it does |
|---|---|
| `upkeep/service.py` | Runs the two in threads of the server, apart from the queue |
| `upkeep/alerts.py` | Failed runs: shown to the owner, and sent once to the channel; tried again when that fails |
| `upkeep/webhook.py` | One message to Teams, Slack or Discord |
| `upkeep/cleanup.py` | Finds old runs, queries and table files every day; deletes only what an admin approved |
| `upkeep/values.py` | Small settings that an admin changes in the web app |

### Workspace files

| File | What it does |
|---|---|
| `workspace/files.py` | Workspace: the file tree users edit (Python files for jobs, SQL, YAML pipelines, notes). Every path is jailed |

## Web app: `apps/web/src/`

### Top level

| File | What it does |
|---|---|
| `App.tsx` | Pages and their addresses; loads pages with the editor later |
| `attention.ts` | What needs this person (failed runs, the clean-up), asked every 20 seconds for Home and the menu |
| `api.ts` | Thin typed client for the LiteBricks REST API |
| `lazyPage.ts` | A page in its own file, loaded when it is first opened |
| `main.tsx` | Starts the app and loads the styles in order |
| `monaco-setup.ts` | Bundle Monaco locally (no CDN) with only the languages we need, so the UI works offline |
| `suggestions.ts` | What the editors suggest while typing: SQL words, tables, columns, and the named results of a notebook |
| `theme.ts` | Light, dark or the system's theme |

### Shared parts

| File | What it does |
|---|---|
| `components/CatalogTree.tsx` | Lazy-loading catalog -> schema -> table/volume tree |
| `components/CodeEditor.tsx` | Monaco wrapper. Ctrl/Cmd+Enter -> onRun, Shift+Enter -> onRunNext, Ctrl/Cmd+S -> onSave |
| `components/errorLine.ts` | Finds the line of the code that an error is about |
| `components/Graph.tsx` | Boxes and arrows from left to right, for jobs and lineage |
| `components/Icon.tsx` | One consistent icon set: 24x24 grid, 1.8px rounded stroke, inherits text colour |
| `components/Menu.tsx` | The "⋯" button: actions that are needed less often |
| `components/Permissions.tsx` | The Permissions tab: share, grant, revoke |
| `components/ResultGrid.tsx` | A result: search, sort, copy, download |
| `components/Sidebar.tsx` | The main menu. On a small screen it is closed behind a button at the top |
| `components/ui.tsx` | Shared parts: badges, dialogs, tabs, grids, messages, times |

### Notebook editor

| File | What it does |
|---|---|
| `components/notebook/CellHead.tsx` | The bar on top of a cell: run, engine, name, language, delete |
| `components/notebook/CellOutput.tsx` | What a cell printed and returned, and how long it ran |
| `components/notebook/CellView.tsx` | One cell: its bar, code and result |
| `components/notebook/Markdown.tsx` | Shows text cells; never uses HTML from the text |
| `components/notebook/Notebook.tsx` | A notebook: toolbar and cells |
| `components/notebook/cellKeys.ts` | Keys for a selected cell: add, delete, go to another one |
| `components/notebook/useNotebook.ts` | The cells of a notebook file, and the results of the user's session of that notebook |

### Pages

| File | What it does |
|---|---|
| `pages/Admin.tsx` | The tabs of the Admin page |
| `pages/admin/AlertsTab.tsx` | Admin: the chat channel that hears about failed runs |
| `pages/admin/CleanUpTab.tsx` | Admin: the old things that were found, and the yes or no to delete them |
| `pages/admin/GroupMembers.tsx` | Dialog: who is in a group; add and remove |
| `pages/admin/LineageTab.tsx` | Admin: which table came from which run |
| `pages/admin/RoutingTab.tsx` | Admin: which worker took which task; its parts are in `routing/` |
| `pages/admin/routing/Now.tsx` | The picture: master, queues and machines, with what runs now |
| `pages/admin/routing/Shares.tsx` | How many tasks each machine took |
| `pages/admin/routing/RunRoute.tsx` | One run: the route of every task in words |
| `pages/admin/routing/Timeline.tsx` | One run: a band per machine, its tasks as bars |
| `pages/admin/routing/types.ts` | Types and words for these parts |
| `pages/admin/UsersTab.tsx` | Admin: users, groups and the audit log |
| `pages/Catalog.tsx` | The catalog tree and the chosen object |
| `pages/Compute.tsx` | Queues, memory, workers and engines |
| `pages/Connections.tsx` | The list of connections |
| `pages/History.tsx` | Earlier SQL statements |
| `pages/Home.tsx` | The first page: start something, or go on with what you did last |
| `pages/home/NeedsAttention.tsx` | On Home, only when there is something: failed runs, and the clean-up for admins |
| `pages/Login.tsx` | Sign in with Google, by email or with an access token |
| `pages/SqlEditor.tsx` | Write and run SQL, download the result |
| `pages/Workspace.tsx` | Files and notebooks |

### Catalog pages

| File | What it does |
|---|---|
| `pages/catalog/CatalogView.tsx` | One catalog |
| `pages/catalog/CreateDialog.tsx` | Create a catalog, schema or volume |
| `pages/catalog/Files.tsx` | How many files a table has, and the button that joins small ones |
| `pages/catalog/Lineage.tsx` | The lineage graph of a table |
| `pages/catalog/SchemaView.tsx` | One schema: its tables and volumes |
| `pages/catalog/TableTabs.tsx` | Columns, sample data and history of a table |
| `pages/catalog/TableView.tsx` | One table or view |
| `pages/catalog/VolumeView.tsx` | One volume: list, upload, download, delete files |

### Compute page

| File | What it does |
|---|---|
| `pages/compute/Engines.tsx` | DuckDB, Polars and delta-rs: versions and limits |
| `pages/compute/Machines.tsx` | One row per VM: what runs there and its memory |
| `pages/compute/Memory.tsx` | The tasks that used the most memory |
| `pages/compute/Queues.tsx` | Slots, waiting tasks and waiting time per queue |
| `pages/compute/Workers.tsx` | The running workers |

### Connection pages

| File | What it does |
|---|---|
| `pages/connections/ConnectionForm.tsx` | Create or edit a connection |
| `pages/connections/ConnectionView.tsx` | One connection: test it, how to use it |
| `pages/connections/types.ts` | Types for the connection pages |

### Job pages

| File | What it does |
|---|---|
| `pages/jobs/JobDetailPage.tsx` | One job: graph, schedule, runs |
| `pages/jobs/JobEditorPage.tsx` | Make a job: graph, tasks, schedule, parameters |
| `pages/jobs/JobsHead.tsx` | Title and tabs shared by the list of jobs and the list of runs |
| `pages/jobs/JobsPage.tsx` | The list of jobs |
| `pages/jobs/ParamRows.tsx` | Edit parameters as rows of name and value |
| `pages/jobs/RunDetailPage.tsx` | One run: graph, checks, log, repair |
| `pages/jobs/RunsPage.tsx` | The list of runs |
| `pages/jobs/Schedule.tsx` | Pick a common schedule from the list, or write a cron expression |
| `pages/jobs/TaskBox.tsx` | What a box in a job's graph shows |
| `pages/jobs/TaskPanel.tsx` | The settings of one task |
| `pages/jobs/cron.ts` | Schedules in words: "Daily at 02:00" |
| `pages/jobs/shared.tsx` | Names, labels and lists used by the job pages |

### Sign-in page

| File | What it does |
|---|---|
| `pages/login/forms.tsx` | The forms: Google, email, access token, and a new person's name |

### SQL editor

| File | What it does |
|---|---|
| `pages/sql/Results.tsx` | Below the editor: the result of the query, its error, or what to do first |
| `pages/sql/TabBar.tsx` | The open queries: choose, rename, close |
| `pages/sql/useRuns.ts` | What each tab runs, and its last result |
| `pages/sql/useTabs.ts` | The queries of the SQL editor, kept in this browser for each user |

### Workspace pages

| File | What it does |
|---|---|
| `pages/workspace/FileToolbar.tsx` | The bar above a plain file; Validate and Sync for YAML |
| `pages/workspace/FileTree.tsx` | The folders at the left, and the buttons to add to them |
| `pages/workspace/NameDialog.tsx` | Asks for the name of a new file, folder or job, or a new name |
| `pages/workspace/files.ts` | Small facts about workspace paths |
| `pages/workspace/useFolders.ts` | Which folders were read and which are open |

### Styles

| File | What it does |
|---|---|
| `styles/base.css` | Plain elements and small text helpers |
| `styles/blocks.css` | Badges, messages, code, key/value lists and cards |
| `styles/controls.css` | Buttons, inputs and form rows. Fields next to each other have the same height |
| `styles/dialogs.css` | Dialogs |
| `styles/editor.css` | The SQL editor and the file editor |
| `styles/home.css` | The "..." menu, Home, and other small parts |
| `styles/jobs.css` | The graph of a job or of lineage, and the job editor |
| `styles/layout.css` | The menu at the left, pages, and split panes |
| `styles/login.css` | The sign-in page |
| `styles/notebook.css` | Notebook cells and their results |
| `styles/routing.css` | Admin > Routing: the list of runs and the bars of one run |
| `styles/small-screens.css` | Small screens: the menu opens over the page. This file comes last |
| `styles/tables.css` | Tabs, lists and result grids |
| `styles/tokens.css` | Every colour and font of the app, for the light and the dark theme. No other file names a colour |
| `styles/tree.css` | The trees of the catalog, the workspace and connections |

## Tests

| Where | What |
|---|---|
| `apps/api/tests/` | one `test_<part>.py` per part; `conftest.py` has the shared fixtures, `demo_sources.py` small copies of the demo databases |
| `apps/web/e2e/` | a real browser on a real server: the demo job, notebooks, own data and sharing, Home and phone, routing; `screenshots.spec.ts` makes the pictures |
| `infrastructure/example-database/verify.py` | the whole demo through the API with three real databases (CI jobs `docker` and `deploy`); `client.py` calls the API, `features.py` checks what comes after the job |
