#!/usr/bin/env bash
# Back up the catalog, the queue and the keys of the master to /var/backups/litebricks; keep the 14 newest.
# Every deploy and litebricks-backup.timer (each night) run it, as root:
#   sudo bash /opt/litebricks/prod/scripts/backup.sh
# Tables, notebooks and logs are in Azure Blob and not in the file. The file stays on this VM: copy it elsewhere too.
set -euo pipefail
to=/var/backups/litebricks
id="$(docker ps -q --filter status=running --filter label=com.docker.compose.project=litebricks-master \
  --filter label=com.docker.compose.service=litebricks)"
if [ -z "$id" ]; then
  echo "LiteBricks is not running: no backup made"
  exit 0
fi
install -d -m 700 "$to"
docker exec "$id" rm -rf /tmp/backup
docker exec "$id" litebricks backup /tmp/backup
docker cp -q "$id:/tmp/backup/." "$to/"
docker exec "$id" rm -rf /tmp/backup
find "$to" -name 'litebricks-*.tgz' | sort | head -n -14 | xargs -r rm --
find "$to" -name 'litebricks-*.tgz' | sort | tail -n 1
