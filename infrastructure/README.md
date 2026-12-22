# Infrastructure

| Folder | What it is |
|---|---|
| `docker/` | the image: Node builds the web app, Python runs the server |
| `non-prod/` | development, CI and the demo: LiteBricks, its workers and Azurite; `example-sources/` has the three demo databases |
| `prod/` | a master VM and worker VMs, the [file that creates the Azure resources](../docs/infrastructure/azure.md), and the [deploy from GitHub](../docs/infrastructure/deploy.md); CI runs them on one computer, **not run on Azure yet**. Also the firewall for Python cells and the script that creates the GitHub placeholders |
| `scripts/` | sizes the queue workers from the machine's CPU and RAM |

How to use them: [docs/infrastructure/overview.md](../docs/infrastructure/overview.md).
