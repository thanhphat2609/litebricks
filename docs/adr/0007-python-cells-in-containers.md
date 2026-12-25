# 0007 Python cells run in containers of their own

Status: accepted (2026-12-22)

**Context.** Python cells ran in the process that holds the storage key and the catalog. So every user could read every file and every key.

**Decision.** That process no longer runs the user's Python. It runs SQL, where permissions are checked, and starts **one container per open notebook or running task** for the Python cells.
The two talk only over a pipe: JSON messages, and data as Arrow. The container has no volume, no key, no Linux capability, a read-only disk, and limits for memory, CPU and processes.
Its network has only sandboxes in it, and they cannot reach each other. It can reach the internet, because notebooks call APIs.

| Not chosen | Why |
|---|---|
| Linux users or namespaces inside the worker | need more rights for the worker, and are easy to get wrong |
| The whole notebook in the container | it would need the storage key for its SQL cells |
| gVisor, Firecracker | stronger, but one more thing to install; possible later without changing the notebooks |

**Consequences.**

- The worker needs the Docker socket, which is as good as root on the VM. It never runs user code, and the container never sees the socket.
- Frames are copied between the two sides, but only when the other side needs them. A notebook with only SQL starts no container.
- The first Python cell takes about a second longer.
- `.py` files use the `litebricks` library, which needs the key. Where people are kept apart, only admins may run them.
- `LITEBRICKS_SANDBOX=process` (the default outside Docker) runs the same code in a plain process. It is easy to use on a laptop and is **not** a barrier.
- On Azure, containers can ask the VM for its managed identity at `169.254.169.254`. The VM's firewall must block that for the bridge `lb-sandbox` (milestone 8).
- Workers remove the containers of dead workers. Each container carries the ID of its LiteBricks installation, so two installations on one Docker leave each other's containers alone.
