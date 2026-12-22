# Production

**Not ready yet.** A team can share a server, but the deploy on Azure is milestone 8 of the [roadmap](../roadmap.md) and nothing has run on a real account.

| Needed | State |
|---|---|
| Real sign-in | [Google Sign-In](sign-in.md) is built; not tried with a real Google client |
| Code kept apart | built: Python cells run in containers, see [decision 0007](../adr/0007-python-cells-in-containers.md) |
| HTTPS, and deploy from GitHub | milestone 8, see [decision 0005](../adr/0005-deploy-over-ssh-from-github-actions.md) |
| Several VMs | built: [Many VMs](../infrastructure/multi-vm.md); CI runs the files, not tried on real VMs |
| Backup | built: `litebricks backup` and `restore`; a schedule and a copy off the VM come with milestone 8 |

## Prepare the GitHub secrets and variables

One command creates every name the deploy will need, with **placeholder** values and deploys switched off. Run it once where `gh` is signed in as someone who may change the repository's settings:

```bash
bash infrastructure/prod/scripts/github-placeholders.sh
```

It never replaces a value that exists. Put in the real values later in **Settings > Secrets and variables > Actions**.

## Back up and restore

`litebricks backup <folder>` writes the data folder to one file, also while the server runs. `--keep 7` keeps the 7 newest. For the non-prod stack:

```bash
make backup
```

It works the same with SQLite and with Postgres. The file holds the catalog and **`secret.key`**, without which saved connection passwords cannot be read again. So keep it as safe as a password, on another machine.
With Azure Blob, tables, notebooks and logs are in the storage account and **not** in the file: turn on soft delete and versions there.

To restore, stop LiteBricks and use an **empty** data folder; `restore` never replaces data:

```bash
litebricks --home ./lb_data restore litebricks-20261222-020000.tgz
```

The newest blobs can be ahead of an older catalog: a table that was made after the backup is then in the storage but not in the catalog.

## Security

- Permissions are checked for SQL and the API. Python cells run in containers without keys, other people's files, or a way to the storage.
- **On an Azure VM, run `sudo infrastructure/prod/scripts/sandbox-firewall.sh`** (after each reboot). Without it a cell can ask for the storage token of the VM's managed identity, or reach Postgres. CI tests the rules; not tried on Azure yet.
- Workers can use the Docker socket, which is as good as root on the VM. They run no user code, except `.py` files of admins.
- Non-admins only open `Users/<name>/`, and a job only runs files from its owner's folder. Nobody can run another person's changeable code with their own rights.
- DuckDB runs without access to files or the internet, except the volumes the caller may read.
- Tokens are stored as hashes. TLS is not built in: listen on `127.0.0.1`, or put HTTPS in front.
