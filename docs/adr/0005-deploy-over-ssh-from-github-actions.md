# 0005 Deploy over SSH from GitHub Actions

Status: accepted (2026-12-22), built in milestone 8. The image is now built by GitHub and not on the VM

**Context.** A few VMs, and one person who runs them. [data-platform-dbtcore-ui](https://github.com/thanhphat2609/data-platform-dbtcore-ui) already deploys this way.

**Decision.** Do the same here:

1. CI passes on `main`, then the deploy workflow starts. It can also be started by hand for an older commit, which is the rollback.
2. It makes the settings of each VM from **GitHub secrets and variables** and checks them before it touches a VM.
3. It connects over SSH with its own key and pinned host keys. **Workers are reached through the master**, so they need no public address. A new VM is prepared on the first run.
4. It builds the image once and copies it to every VM. All VMs run exactly the same image, no VM spends its CPUs on a build, and no registry is needed.
5. It makes a backup, starts the master, and waits until it is healthy. Then it starts the workers and checks that the master sees them.
6. It checks `https://<DOMAIN>/api/health`.

Nothing deploys until the variable `PROD_DEPLOY_ENABLED` is `true`. GitHub needs no registry and no Azure login.

The names are in the [deploy guide](../infrastructure/deploy.md).

**Consequences.**

- There is a short break at each deploy, and a running task is queued again.
- A failed deploy is not undone by itself: the workers stay as they were, and an older commit can be deployed by hand.
- Whoever can change `main` or the workflow can reach the VMs. Protect the branch.
- The SSH user needs `sudo` without a password, as Azure sets it up.
