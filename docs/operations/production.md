# Production

**Not ready for real users yet.** A demo ran on three Azure VMs on 2026-12-25, but only for a short time and with made-up data. What is open is in the table and in the [roadmap](../roadmap.md).

| Needed | State |
|---|---|
| Real sign-in | [Google Sign-In](sign-in.md) is built; not tried with a real Google client |
| Code kept apart | built: Python cells run in containers, see [decision 0007](../adr/0007-python-cells-in-containers.md) |
| HTTPS, and deploy from GitHub | built: [Deploy](../infrastructure/deploy.md); CI runs the deploy script against its own machine; it also ran on Azure |
| Several VMs | built: [Many VMs](../infrastructure/multi-vm.md); CI runs the files; they also ran on three real VMs |
| Backup | built: before each deploy and every night, on the master VM. **A copy off the VM is not built yet** |

## Back up and restore

`litebricks backup <folder>` writes the data folder to one file, also while the server runs. `--keep 7` keeps the 7 newest. For the non-prod stack:

```bash
make backup
```

It works the same with SQLite and with Postgres. The file holds the catalog and **`secret.key`**, without which saved connection passwords cannot be read again. So keep it as safe as a password, on another machine.
With Azure Blob, tables, notebooks and logs are in the storage account and **not** in the file: turn on soft delete and versions there.

On a master VM the backups are in `/var/backups/litebricks` (the 14 newest). Copy them to another place too: `sudo bash /opt/litebricks/prod/scripts/backup.sh` makes one now and prints its name.

To restore, stop LiteBricks and use an **empty** data folder; `restore` never replaces data:

```bash
litebricks --home ./lb_data restore litebricks-20261222-020000.tgz
```

The newest blobs can be ahead of an older catalog: a table that was made after the backup is then in the storage but not in the catalog.

## Clean up old things

![Clean-up: the list, and the button to approve it](../images/ui-clean-up.png)

Once a day LiteBricks looks for old things and makes a list. **It never deletes by itself**: an admin opens **Admin > Clean-up**, ticks what may go and approves it. When the list is long, Home tells admins about it. *Not now* asks again in a week.

| On the list | What stays |
|---|---|
| Runs older than 90 days (or 30, 180, 365), with their logs and data checks | the newest 20 runs of each job, and all that still run |
| Queries of that age in the query history | |
| Files that tables have not used for 7 days (`VACUUM`) | the data of today; but a table can no longer be read or restored as it was more than 7 days ago |

Notebooks, volumes, external tables and the audit log are never on the list. The audit log keeps who approved what. Deleting cannot be undone; the storage account can keep deleted files for some days if you turn on soft delete there.
Clean-up and alerts run in the server (`litebricks serve`), not in the workers.

## Security

- Permissions are checked for SQL and the API. Python cells run in containers without keys, other people's files, or a way to the storage.
- **On an Azure VM, run `sudo infrastructure/prod/scripts/sandbox-firewall.sh`** after each reboot; the deploy sets this up for you. Without it a cell can ask for the storage token of the VM's managed identity, or reach Postgres. CI tests the rules; not tried on Azure yet.
- Workers can use the Docker socket, which is as good as root on the VM. They run no user code, except `.py` files of admins.
- Non-admins only open `Users/<name>/`, and a job only runs files from its owner's folder. Nobody can run another person's changeable code with their own rights.
- DuckDB runs without access to files or the internet, except the volumes the caller may read.
- Tokens are stored as hashes. TLS is not built in: listen on `127.0.0.1`, or put HTTPS in front.
