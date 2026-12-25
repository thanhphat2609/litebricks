# Deploy from GitHub

After you merge to `main` and CI is green, GitHub puts the new version on the master VM and then on the worker VMs. Until you switch it on, nothing deploys.

> CI runs the real deploy script against its own machine, over SSH, on every pull request. It ran on Azure on 2026-12-25, on a master VM and two worker VMs, with a storage account key. **Not tried there:** managed identity.

```mermaid
flowchart LR
  merge([Merge to main]) --> ci[CI is green] --> check[Check settings] --> build[Build the image once]
  build --> backup[Backup] --> master[Master] --> workers[Workers] --> site[Check the site]
```

If a step fails, the next ones do not run. So a broken master never reaches the workers.

## What you need

**[One script creates all of this in Azure](azure.md)**, except the key. If you make it yourself:

| | |
|---|---|
| Master VM | Ubuntu, 4 CPUs, 16 GB, 64 GB disk, a **fixed** public address, and a DNS name (Azure gives a free one: `name.region.cloudapp.azure.com`) |
| Worker VMs, optional | Ubuntu, 8 CPUs and 32 GB fit the default sizes; in the same virtual network. They need a way **out** to the internet, but nobody has to reach them. Without a worker, jobs stay in the queue |
| Ports | open 80 and 443 on the master for everyone. SSH too, because GitHub has no fixed address: use keys only. 5432 only between the VMs |
| Storage account | a normal one (hierarchical namespace off). Each VM has a **managed identity** with the role *Storage Blob Data Contributor* on it |
| SSH key | one key **without a passphrase**, only for the deploy, on every VM |

Docker and the firewall on the VMs are installed by the first deploy.

## Set it up

**1.** Make the SSH key, and keep it safe:

```bash
ssh-keygen -t ed25519 -N '' -f ~/.ssh/litebricks_deploy
```

**2.** Create the VMs and the storage: [Create the Azure resources](azure.md). The script prints the next command with your values.

**3.** Put the values into GitHub. This also makes the database password and the key for saved passwords:

```bash
bash infrastructure/prod/scripts/github-secrets.sh --host 20.1.2.3 --workers 10.0.1.11 \
  --domain litebricks.westeurope.cloudapp.azure.com --email you@company.com --storage-account mylake \
  --key ~/.ssh/litebricks_deploy --new-keys
```

Move the file it names into your password manager. **Use `--new-keys` only this first time.**

No VMs yet? `github-placeholders.sh` creates the names with placeholder values. The deploy refuses placeholders.

**4.** Switch it on, then start it: **Actions > deploy > Run workflow**.

```bash
gh variable set PROD_DEPLOY_ENABLED --body true
```

**5.** Sign in. **Google is not needed**: without a Google client the server uses the admin token. Show it with:

```bash
ssh -i ~/.ssh/litebricks_deploy azureuser@20.1.2.3 docker exec litebricks-master-litebricks-1 cat /data/admin_token
```

This token can do everything, so do not share it.

**More people, still without Google** (good for a demo): in **Admin > Users & audit** make a user, for example `demo`, and press **Create token**. They sign in with that token and get their own code folder and database. The sign-in by email of the local demo is not offered here: it does not check the address, so anybody on the internet could type yours.

When you have a [Google client](../operations/sign-in.md), fill in the four Google names below and deploy again.

## All names

In **Settings > Secrets and variables > Actions**:

| Name | Kind | Value |
|---|---|---|
| `PROD_VM_HOST` | secret | public address of the master |
| `PROD_WORKER_HOSTS` | secret | private addresses of the workers, with commas; `none` = no workers |
| `PROD_SSH_USER`, `PROD_SSH_PRIVATE_KEY`, `PROD_SSH_KNOWN_HOSTS` | secret | how GitHub gets in; the last one holds the host keys of **all** VMs |
| `POSTGRES_PASSWORD` | secret | letters and digits. Do not change it later: Postgres keeps the first one |
| `LITEBRICKS_SECRET_KEY` | secret | for saved connection passwords. The deploy refuses another key |
| `DOMAIN`, `ACME_EMAIL` | variable | the name of the site, and an email address for the certificate |
| `LITEBRICKS_STORAGE_URI`, `AZURE_STORAGE_ACCOUNT_NAME` | variable | `az://litebricks`, and the storage account |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | secret | later, for Google sign-in |
| `LITEBRICKS_ADMIN_EMAIL`, `LITEBRICKS_ALLOWED_EMAILS` | variable | with Google: the admin, and who may come in |
| `PROD_SSH_PORT` | variable | 22 |
| `PROD_DEPLOY_ENABLED` | variable | `true` switches deploys on |

Every other name in `multi-vm/master/.env.example` and `multi-vm/worker/.env.example` can be a variable too, for example `LB_HEAVY_MEM` for more memory. The sizes are the same on all workers.

## Day to day

| You want to | Do |
|---|---|
| Go back to an older version | Run workflow, with that commit. The database is not turned back |
| Add a worker VM | run `github-secrets.sh` again with all workers and **without** `--new-keys`, then deploy |
| Remove a worker VM | the same with fewer workers, and stop or delete the VM yourself |
| Deploy when the server is broken | it makes a backup first; if that fails, tick **skip_backup** |
| Stop all deploys | set `PROD_DEPLOY_ENABLED` to `false` |
| Start the example databases for a demo | the deploy puts them on the master, but does not start them: [Prepare the demo](../getting-started/demo-setup.md#on-azure) |
| See what is in the storage | [`check-storage.sh`](azure.md#look-inside-the-storage) |
| Look at a VM | `ssh` to it; the files are in `/opt/litebricks/prod/multi-vm`. Do not change them there: the next deploy replaces them |

Each deploy has a short break. Running tasks go back to the queue and start again, so deploy when no long job runs.
