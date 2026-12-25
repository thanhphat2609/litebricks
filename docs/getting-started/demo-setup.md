# Prepare the demo

Do this the day before. LiteBricks and the three example databases are two separate things: `infrastructure/example-database` holds the databases, the notebooks of the demo and a script that tries everything. You start the databases for a demo and remove them afterwards.

| Database | Holds | Rows |
|---|---|---|
| MySQL `shop` | orders | 5000 |
| PostgreSQL `crm` | customers, with older versions of them | 400 |
| SQL Server `erp` | products | 40 |

The data is made up, and a little messy on purpose: `Shipped ` and `COMPLETED`, names in capitals, two spellings of a category.

> CI does all of this on every change: the local way, and the Azure way with the real deploy script on one computer. It also passed on three real Azure VMs on 2026-12-25. **Not tried yet:** Docker Desktop on Windows.

## On Azure

First [create the VMs](../infrastructure/azure.md) and [deploy](../infrastructure/deploy.md). The deploy also copies the folder with the databases to the master VM. With `create.sh --workers 2` you can show how a task moves to another VM; it needs a quota of 12 CPUs and costs more.

**1.** Let SSH use your key, for all commands below. Use your own address instead of `20.1.2.3`:

```bash
eval "$(ssh-agent)" && ssh-add ~/.ssh/litebricks_deploy
```

**2.** Start the databases. It ends when all three have their data:

```bash
ssh azureuser@20.1.2.3 "cd /opt/litebricks/example-database && cp .env.azure.example .env && docker compose up -d --wait"
```

They use the master's private address `10.0.1.10`. The internet cannot reach them. They need about 1 to 2 GB of memory and never more than 4 GB.

**3.** Show the admin token, and sign in with it at `https://NAME.LOCATION.cloudapp.azure.com`:

```bash
ssh azureuser@20.1.2.3 docker exec litebricks-master-litebricks-1 cat /data/admin_token
```

Sign-in with only an email address is for the local demo. It does not check the address, so it is not possible on Azure.

**4.** For the last step of the demo, [let yourself read the storage account](../infrastructure/azure.md#look-inside-the-storage).

## On your computer

You need Docker with at least 8 GB of memory, and port 8000. In PowerShell, `cp` works too.

**1.** Start LiteBricks. The first time takes some minutes:

```bash
cd infrastructure/non-prod
cp .env.example .env
docker compose up -d --build --wait
```

On Linux, use `make up` instead: it also gives the workers the right to start containers.

**2.** Then start the databases. The first time downloads about 1 GB:

```bash
cd ../example-database
cp .env.example .env
docker compose up -d --wait
```

**3.** Open <http://127.0.0.1:8000> and sign in with `admin@gmail.com`. That is the admin; every other Gmail address is a normal user.

## Try everything with one command

It does the demo through the API and checks the results, in about a minute. It ends with `PASS`:

```bash
python infrastructure/example-database/verify.py run --token ADMIN_TOKEN
```

For Azure, add where the site and the databases are:

```bash
python infrastructure/example-database/verify.py run --token ADMIN_TOKEN --url https://NAME.LOCATION.cloudapp.azure.com --host 10.0.1.10
```

It leaves things behind: the users `demo` and `demo_guest`, the group `demo_readers`, the connections, the tables and the job `lakehouse_demo`. Before the live demo, delete the job and the three connections in the web app; the notebooks replace the tables. On your computer you can also start again from zero: `docker compose down -v` in `non-prod`, then step 1.

**Also click through the [demo](demo.md) once yourself.** The script does not test your screen, your browser or your timing.

## After the demo

Stop the databases and delete their data, on your computer in `infrastructure/example-database`:

```bash
docker compose down -v
```

On Azure:

```bash
ssh azureuser@20.1.2.3 "cd /opt/litebricks/example-database && docker compose down -v"
```

Then [stop the VMs](../infrastructure/azure.md#save-money), so that they cost less.

## If something fails

| You see | Do |
|---|---|
| `network litebricks-net ... could not be found` | On your computer: start LiteBricks first. On Azure: `.env` must be a copy of `.env.azure.example` |
| `cannot assign requested address` | The master has another private address: put it in `EXAMPLE_ADDRESS` in `.env` |
| A database is not healthy | `docker compose ps -a`, then `docker compose logs sqlserver` (or `mysql`, `postgres`) in the folder of the databases |
| Port 8000 is taken | set `LB_PORT=8080` in `non-prod/.env` |
| LiteBricks cannot reach the storage (your computer) | `docker compose restart azurite litebricks` in `non-prod` |
