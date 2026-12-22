# 0005 Deploy over SSH from GitHub Actions

Status: accepted (2026-12-22), to be built in milestone 8

**Context.** One VM, and one person who runs it. [data-platform-dbtcore-ui](https://github.com/thanhphat2609/data-platform-dbtcore-ui) already deploys this way.

**Decision.** Do the same here:

1. CI passes on `main`, then the deploy workflow starts. It can also be started by hand for an older commit, which is the rollback.
2. It writes the VM's `.env` from **GitHub secrets and variables** and checks it before touching the VM.
3. It connects over SSH with its own key and a pinned host key, and prepares the VM on the first run.
4. It copies the sources, builds the image on the VM, starts the stack and checks `https://<DOMAIN>/api/health`.

Nothing deploys until the variable `PROD_DEPLOY_ENABLED` is `true`. GitHub needs no registry and no Azure login.

| Name | Kind | Value |
|---|---|---|
| `PROD_WORKER_HOSTS` | secret | the worker VMs, separated by commas; empty = none |
| `POSTGRES_PASSWORD` | secret | the catalog and the queue of the master; letters and digits only |
| `PROD_VM_HOST`, `PROD_SSH_USER`, `PROD_SSH_PRIVATE_KEY`, `PROD_SSH_KNOWN_HOSTS` | secret | how GitHub reaches the VM |
| `LITEBRICKS_SECRET_KEY` | secret | encrypts saved connection passwords; made once, **back it up** |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | secret | [Google Sign-In](../operations/sign-in.md) |
| `DOMAIN`, `ACME_EMAIL` | variable | public address and HTTPS certificate |
| `LITEBRICKS_STORAGE_URI`, `AZURE_STORAGE_ACCOUNT_NAME` | variable | where the data is; the VM's managed identity gives access, so there is no storage key |
| `LITEBRICKS_ADMIN_EMAIL`, `LITEBRICKS_ALLOWED_EMAILS` | variable | who may sign in with Google |
| `PROD_SSH_PORT` | variable | only if SSH is not on 22 |
| `PROD_DEPLOY_ENABLED` | variable | the on/off switch |

`infrastructure/prod/scripts/github-placeholders.sh` creates all of them with placeholder values and deploys switched off.

**Consequences.** Still to build: the workflow, which writes the secret key to a file on each VM, updates the master before the workers, and makes a backup before each release. A deploy restarts the workers, and a running task is queued again.
