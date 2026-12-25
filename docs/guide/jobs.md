# Jobs

A job runs notebooks in the order you draw. **Jobs > Create job**, add tasks, choose a notebook for each and tick what it runs after.
Tasks that do not wait for each other run at the same time. Everything is set in the page: schedule, parameters, and per task the queue, retries and timeout.

![A job: its graph, schedule and runs](../images/ui-job.png)

- **Run page:** the graph with status, engines, **the most memory each task used** (SQL and Python apart) and data checks, and a log of every cell with its result.
- **Repair run** runs only the failed and skipped tasks of a run again, with the same parameters.
- **Run with parameters:** change `run_date` to load an old day again.
- **Lineage** (Catalog > a table > Lineage) shows which notebook and cell wrote a table.
- Notebooks pass data to each other through **tables**, not memory: each task is its own process.
- A job runs **as its owner**, with the owner's permissions.

![A run with its graph and log](../images/ui-run.png)

## When a run fails

The owner of the job sees it on **Home** under *Needs your attention*, and as a number next to **Jobs** in the menu, until they open the run or press *Mark as seen*. If a repair run then succeeds, the alert goes away.

It can also go to a channel in Teams, Slack or Discord. An admin sets it once for all jobs: **Admin > Alerts**, paste the webhook address of the channel, **Save**, **Send a test**.
A message has the names of the job, its owner and the failed tasks, and a link if `LITEBRICKS_PUBLIC_URL` is set; never data or error texts. If the channel does not answer, LiteBricks tries 5 times and shows the reason in **Admin > Alerts**.

## Queues

Each task waits in a **queue** (`etl` by default, `heavy` for big ones; choose it per task) until a worker of that queue has a free slot.
Runs over the job's *max concurrent runs* wait their turn. If a worker dies, its task is queued again after 30 seconds, so **writes must be safe to repeat**
(replace or `MERGE`, not only append). Open notebooks use their own queue, `interactive`. **Compute** shows for each queue how many tasks run and wait and how long they waited in the last day, how much memory each machine has left, and which tasks used the most.

![Compute: queues, memory and workers](../images/ui-compute.png)

| You see | What to do |
|---|---|
| Tasks wait long, and memory is free | more tasks at once or another worker for that queue |
| Tasks wait long, and memory is full | move the big ones to `heavy`, or start them at another time |
| One task uses far more than the others | `heavy`, and select fewer columns or days |

### Which worker took which task

**Admin > Routing** (admins only) shows how tasks find a worker:

- **Now:** the master, the queues, and each machine with its busy places and running tasks.
- **Tasks per machine:** how many tasks each machine took in the last 24 hours, 7 or 30 days, how many failed or moved away, and how long they waited.
- **One run:** a line of time for each machine, and the route of every task in words. A task that moved because its worker died or was stopped shows both workers.

![Routing: a master, two workers, and one run](../images/ui-routing.png)

The master does not choose a worker. **A worker with a free place takes the task that has waited longest** in its queues. So the numbers need not be equal: a small job can run on one worker while the other one does nothing.
Runs from before this page was added are not shown. When an admin approves the clean-up of old runs, their routes go too.

Limits are in [Settings](../operations/settings.md).

## Older way: YAML pipelines

These keep working for existing jobs but get no new features. A YAML file in the workspace is the source of truth for its job:

```yaml
name: daily_orders
schedule: {cron: "0 2 * * *", timezone: UTC, paused: true}
tasks:
  - key: load
    file: Users/<you>/etl/orders.py
  - key: report
    file: Users/<you>/etl/report.py
    depends_on: [load]
    retries: 1
```

In the Workspace press **Validate**, then **Sync as job** (API: `POST /api/2.1/jobs/yaml/validate` and `/yaml/sync`). Unknown keys are errors, one file maps to one job,
and a job made from YAML is changed in its file, not in the page. `GET /api/2.1/jobs/{id}/yaml` gives an existing job as YAML.

Plain `.py` files can also be tasks. They use the `litebricks` library (`import litebricks as lb`; `lb.sql`, `lb.table`, `lb.read_sql`), which also gets no new features. Where Python cells run in containers, only admins may run `.py` files, because the library needs the storage key.
