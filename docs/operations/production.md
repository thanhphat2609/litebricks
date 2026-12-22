# Production

**Not ready yet.** Today LiteBricks is good for development, demos and a small group that trusts each other. Milestones 5 and 7 of the [roadmap](../roadmap.md) make it ready.

| Needed | State |
|---|---|
| Real sign-in | access tokens work; Google Sign-In is milestone 5 |
| Code kept apart | a notebook or job is a process with the server's file access, **not a sandbox**; milestone 5 gives each task a container |
| One-VM compose file with HTTPS, and deploy from GitHub | milestone 7, see [decision 0005](../adr/0005-deploy-over-ssh-from-github-actions.md) |
| Several VMs | designed only, see [Many VMs](../infrastructure/multi-vm.md) |
| Backup | by hand, see below |

## Prepare the GitHub secrets and variables

One command creates every name the deploy will need, with **placeholder** values and deploys switched off. Run it once where `gh` is signed in as someone who may change the repository's settings:

```bash
bash infrastructure/prod/scripts/github-placeholders.sh
```

It never replaces a value that exists. Put in the real values later in **Settings > Secrets and variables > Actions**.

## Back up

The data folder holds the catalog (`metastore.db`) and **`secret.key`**. Without that key, saved connection passwords cannot be read again. For the non-prod stack:

```bash
docker run --rm -v litebricks-nonprod_lb_data:/data -v "$PWD":/backup alpine tar czf /backup/lb_data-$(date +%F).tgz -C /data .
```

Tables, notebooks and logs are in the storage account; use its own backup (soft delete, versions).

## Security

- Permissions are checked for SQL and the API. They do not stop Python code from reading files the server can read. Give accounts only to people you trust.
- Non-admins only open `Users/<name>/`, and a job only runs files from its owner's folder. Nobody can run another person's changeable code with their own rights.
- DuckDB runs without access to files or the internet, except the volumes the caller may read.
- Tokens are stored as hashes. TLS is not built in: listen on `127.0.0.1`, or put HTTPS in front.
