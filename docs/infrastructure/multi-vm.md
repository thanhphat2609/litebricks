# Many VMs: a master and workers

One VM is enough to start. Add worker VMs when jobs make the web app slow, or when tasks wait although every CPU is busy. **A task still runs on one VM**, so one query does not get faster.

> CI starts a master and two workers from these files and stops one worker in the middle of a job. That is one computer that plays three. On 2026-12-25 it also ran on three real Azure VMs: a worker was killed during a job, and the other worker finished it.

```mermaid
flowchart LR
  user([Browser]) -->|HTTPS 443| caddy
  subgraph master[Master VM]
    caddy[Caddy] --> app[LiteBricks server<br/>pages, API, scheduler, SQL editor]
    app --> pg[(Postgres<br/>catalog, task queue)]
    nb[Open notebooks] --> pg
  end
  subgraph w1[Worker VM 1]
    e1[etl]
    h1[heavy]
  end
  subgraph w2[Worker VM 2]
    e2[etl]
    h2[heavy]
  end
  w1 -->|asks for tasks, 5432| pg
  w2 -->|asks for tasks, 5432| pg
  app --> blob[(Azure Blob<br/>tables, notebooks, logs)]
  nb --> blob
  w1 --> blob
  w2 --> blob
```

## How a job gets to a worker

1. **Run now** or the schedule puts the tasks in the queue, which is a table in Postgres.
2. A worker of the right queue takes the task that has waited longest. The master never calls a worker, so a worker VM opens **no port**.
3. The worker copies the notebook from Azure Blob, runs it, and writes the tables to Azure Blob. Its log is copied every few seconds, so you can read it in the web app while the task runs.
4. The worker says "I am alive" every few seconds. After 30 seconds of silence another worker runs the task **from the start**, so writes must be safe to repeat.

**Admin > Routing** shows [which VM took which task](../guide/jobs.md#which-worker-took-which-task).

**[Deploy from GitHub](deploy.md) does the steps below for you.** They are here to understand it, or to do it by hand.

## What you need

| | |
|---|---|
| Master VM | 4 CPUs, 16 GB: it also runs the SQL editor and open notebooks |
| Worker VM, one or more | for example 8 CPUs, 32 GB, and free disk for large joins ([benchmark](../operations/benchmark.md)) |
| A storage account | plain Blob; both VMs with a managed identity that has the role *Storage Blob Data Contributor* |
| A private network | all VMs in one Azure virtual network |
| The image | in a registry, or built on each VM and tagged with the same name |

| From → to | Port |
|---|---|
| Internet → master | 443, and 80 for the certificate |
| Worker → master, private address | 5432 |
| All VMs → Azure Blob | 443 |

Close everything else. **Never open 5432 to the internet.**

## 1. Every VM

Install Docker. Then keep Python cells away from the private network and the VM's identity. Do this again after each reboot (`@reboot` in root's crontab):

```bash
sudo infrastructure/prod/scripts/sandbox-firewall.sh
```

## 2. The key and the password

Once, on the master. The key encrypts saved connection passwords; without it they cannot be read again, so **keep a copy in a safe place**.

```bash
sudo mkdir -p /etc/litebricks
openssl rand -base64 32 | tr '+/' '-_' | sudo tee /etc/litebricks/secret.key > /dev/null
sudo chown 10001 /etc/litebricks/secret.key && sudo chmod 400 /etc/litebricks/secret.key
```

Copy this file to the same place on every worker VM, with the same owner and mode. Make the password for Postgres:

```bash
openssl rand -hex 24
```

## 3. Master

```bash
cd infrastructure/prod/multi-vm/master && cp .env.example .env
```

Fill in `.env`, then:

```bash
docker compose up -d --wait
```

Sign in with [Google](../operations/sign-in.md), or with the admin token:

```bash
docker compose exec litebricks cat /data/admin_token
```

## 4. Each worker VM

```bash
cd infrastructure/prod/multi-vm/worker && cp .env.example .env
```

Fill in `.env`: another `LB_VM` on each VM; the image, password, storage and queues as on the master. Then:

```bash
docker compose up -d
```

**Compute** in the web app now lists the machine and its queues. Without it, look at `docker compose logs`.

Docker does not start a container that asks for more CPUs than the VM has. To get shares that fit the VM: `python3 infrastructure/scripts/gen_queues.py --target worker-vm --queues etl:1,heavy:2`. Start the file it writes **instead of** the other one, from the same folder.

## Day to day

| You want to | Do |
|---|---|
| Add a VM | step 1, the key, step 4. Nothing changes on the master |
| Remove a VM | `docker compose down` there: its tasks go back to the queue |
| Update | the master first, then the workers. The new master adds what is missing to the tables |
| Restart Postgres | just do it: workers wait up to 5 minutes to report a result, and nobody is taken for dead because Postgres was away. A SQL statement that runs at that moment can fail |
| Back up | `docker compose exec litebricks litebricks backup /tmp/b`, then `docker compose cp litebricks:/tmp/b .`; see [Production](../operations/production.md) |

## From one VM to several

A backup of a one-VM installation can be restored into Postgres, **if its tables are in Azure Blob** (not on the local disk) and the new installation uses the same `LITEBRICKS_STORAGE_URI`.

1. Stop the old installation and make a backup.
2. Take `secret.key` out of the backup (`tar xzf backup.tgz secret.key`) and use it in step 2 above instead of a new one.
3. Before the first `up` of the master, let the container read the file and restore. It refuses a database that is in use, and another key:

```bash
sudo chown 10001 backup.tgz
```

```bash
docker compose run --rm -v "$PWD/backup.tgz:/backup.tgz:ro" litebricks restore /backup.tgz
```

## Limits

- The master is one machine: when it is down, nobody can sign in and no task starts. Running tasks go on and report when it is back.
- Traffic to Postgres is encrypted, but the worker does not check the master's certificate. Keep it inside the private network.
- All VMs use the same Postgres user. Whoever controls a worker VM controls the installation.
- One change at a time is written to Postgres. That is plenty for some hundred tasks per minute, not for thousands.
