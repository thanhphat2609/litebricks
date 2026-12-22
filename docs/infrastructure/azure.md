# Create the Azure resources

One file, `infrastructure/prod/azure/main.bicep`, describes everything LiteBricks needs in Azure. One script runs it.

> CI checks that the file compiles and tests the script with a stand-in for Azure. **Nobody has run it on a real Azure account yet.**

| It creates | Details |
|---|---|
| Master VM | Ubuntu 24.04, 4 CPUs, 16 GB, 64 GB disk, with a fixed address and a free name: `NAME.LOCATION.cloudapp.azure.com` |
| Worker VMs | one by default; 4 CPUs, 16 GB, 128 GB disk; closed for the internet |
| Storage account | tables, notebooks and logs; deleted files can be brought back for 7 days; no account keys |
| Managed identity | the VMs may read and write this storage, without a password |
| Network and rules | open for everyone: 80, 443 and SSH (keys only) on the master. Postgres only inside the network |

**This costs money.** You pay for each VM while it runs, and for disks, public addresses and storage all the time. Look up your region in the [price calculator](https://azure.microsoft.com/pricing/calculator/) first, and set a budget alert in Azure.

## Run it

You must be **Owner** of the subscription. Open the [Azure Cloud Shell](https://shell.azure.com) (Bash), get this repository, and make the deploy key if you have none:

```bash
ssh-keygen -t ed25519 -N '' -f ~/.ssh/litebricks_deploy
```

Keep a copy of both key files in your password manager: a Cloud Shell can lose its files. Then:

```bash
bash infrastructure/prod/azure/create.sh --name mylake --location westeurope --key ~/.ssh/litebricks_deploy
```

It shows what it will create and waits for your **yes**. At the end it prints the command for the next step of [Deploy from GitHub](deploy.md).

`--name` must be free in that region, because it is part of the web address. `--workers`, `--master-size` and `--worker-size` are optional.

## Sizes

The defaults are small, because a new Azure account may use only a few CPUs per region. If Azure answers *quota exceeded*, ask for more under **Quotas** in the portal, or take another region.

The default sizes of LiteBricks are for a worker with 8 CPUs and 32 GB (`--worker-size Standard_D8as_v5`). **For the small worker, set these GitHub variables before you deploy:**

| Variable | Value |
|---|---|
| `LB_HEAVY_MEM` | `6g` |
| `LB_HEAVY_DUCKDB_MEM` | `3GB` |
| `LB_PYTHON_MEM` | `1g` |

## Save money

Stop the VMs when nobody uses them. You then pay only for disks, addresses and storage:

```bash
az vm deallocate --ids $(az vm list -g litebricks --query "[].id" -o tsv)
```

Start them again. LiteBricks starts by itself, and the addresses stay the same:

```bash
az vm start --ids $(az vm list -g litebricks --query "[].id" -o tsv)
```

A nightly job does not run while the VMs are stopped, and a deploy fails.

## Change or remove

| You want to | Do |
|---|---|
| Add a worker | run `create.sh` again with **all** the same options and a higher `--workers`, then `github-secrets.sh` without `--new-keys`, then deploy |
| Other sizes | the same with `--master-size` or `--worker-size`; Azure restarts the VM |
| Use your own domain | make a DNS record for it that points to the master, and change the GitHub variable `DOMAIN` |
| Delete everything | delete the resource group `litebricks` in the portal. **All tables and backups are gone too** |
