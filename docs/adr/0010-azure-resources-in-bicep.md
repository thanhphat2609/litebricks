# 0010 The Azure resources are one Bicep file

Status: accepted (2026-12-22)

**Context.** The demo needs VMs, a network, a storage account and permissions. Clicking them together takes an hour and is different each time.

**Decision.** `infrastructure/prod/azure/main.bicep` describes them, and `create.sh` runs it after showing what will change. A person runs it, not GitHub: the deploy then needs no login to Azure.

- **Bicep and not Terraform.** Terraform is better for several clouds, but it keeps a state file that must be stored and locked. LiteBricks is Azure only ([0004](0004-azure-blob-only.md)); Azure itself remembers what is there.
- **No keys.** The storage account refuses account keys. One managed identity, shared by all VMs, may read and write its blobs and nothing else.
- **Worker VMs have a public address for their way out**, and no rule lets anybody in. A NAT gateway would be cleaner, but is one more thing to pay for.

**Consequences.** Whoever runs it must be Owner of the subscription or the resource group, because it gives a permission to the identity. Removing a worker VM is done by hand. The local Azurite tests use a key, so the identity has its own test (`tests/test_managed_identity.py`).
