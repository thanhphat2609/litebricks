#!/usr/bin/env bash
# On the master: wait until these worker VMs ask for tasks.   bash check-workers.sh worker-1 worker-2
set -euo pipefail
cd "$(dirname "$0")/../multi-vm/master"
docker compose exec -T litebricks python - "$@" <<'PY'
import json
import sys
import time
import urllib.request

token = open("/data/admin_token").read().strip()
req = urllib.request.Request("http://127.0.0.1:8000/api/2.0/compute", headers={"Authorization": f"Bearer {token}"})
wanted, missing = set(sys.argv[1:]), []
for _ in range(45):
    with urllib.request.urlopen(req, timeout=10) as r:
        missing = sorted(wanted - {m["name"] for m in json.load(r)["machines"]})
    if not missing:
        sys.exit(print("The master sees", ", ".join(sorted(wanted))))
    time.sleep(2)
sys.exit(f"::error::The master does not see {', '.join(missing)}. Is port 5432 open between the VMs?")
PY
