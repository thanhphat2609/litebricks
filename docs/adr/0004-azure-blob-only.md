# 0004 Azure Blob only

Status: accepted (2026-12-22)

**Context.** Supporting several clouds would multiply the testing. The demo is on Azure.

**Decision.** Storage is `az://…` in every environment: the **Azurite** emulator on a laptop and in CI, a real storage account later. Plain Blob, without the hierarchical namespace, because Azurite has none.

**Consequences.** CI runs the whole backend suite twice, on local disk and on Azurite. The demo ran on a real account on 2026-12-25; the suite has not yet, `azure-storage.yml` is ready for it. Other clouds wait until someone needs them.
