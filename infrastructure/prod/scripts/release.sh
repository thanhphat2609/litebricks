#!/usr/bin/env bash
# Start one version on this VM. deploy.sh runs it after it has copied the files, the image and the settings:
#   bash release.sh master|worker NAME MASTER_IP < secret.key
# The secret key comes on stdin, so that it is never in a list of processes.
set -euo pipefail
role="${1:?}" name="${2:?}" master_ip="${3:?}"
cd "$(dirname "$0")/.."
new="/opt/litebricks/$role.env.new" key=/etc/litebricks/secret.key
IFS= read -r secret
exec < /dev/null

if ! sudo test -s "$key"; then
  sudo install -m 400 -o 10001 /dev/null "$key"
  sudo tee "$key" <<< "$secret" > /dev/null
elif [ "$(sudo cat "$key")" != "$secret" ]; then
  echo "::error::LITEBRICKS_SECRET_KEY is not the key on $name. With another key the saved passwords cannot be read"
  exit 1
fi

# before anything changes; it finds the running container, so an old compose file or .env does not matter
if [ "$role" = master ] && [ "${SKIP_BACKUP:-}" != true ]; then sudo bash scripts/backup.sh; fi

(
  umask 077
  {
    cat "$new"
    echo "LB_VM='$name'"
    echo "DOCKER_GID='$(stat -Lc %g /var/run/docker.sock)'"
    echo "LB_SECRET_KEY_PATH='$key'"
    if [ "$role" = master ]; then echo "LB_PRIVATE_IP='$master_ip'"; else echo "LB_MASTER_IP='$master_ip'"; fi
  } > "multi-vm/$role/.env"
)
rm "$new"

# Python cells may not reach the private network: now, after a restart of Docker, and after a reboot
units=(litebricks-firewall.service)
if [ "$role" = master ]; then units+=(litebricks-backup.service litebricks-backup.timer); fi
for unit in "${units[@]}"; do sudo install -m 644 "systemd/$unit" /etc/systemd/system/; done
sudo systemctl daemon-reload
sudo systemctl enable -q litebricks-firewall.service
sudo systemctl restart litebricks-firewall.service
if [ "$role" = master ]; then sudo systemctl enable -q --now litebricks-backup.timer; fi

cd "multi-vm/$role"
if ! docker compose up -d --remove-orphans --wait --wait-timeout 240; then
  docker compose ps -a
  docker compose logs --tail 60
  echo "::error::$name did not start. To go back, run the Deploy workflow with an older commit"
  exit 1
fi
docker compose ps

# keep the three newest versions, to go back quickly
docker images litebricks --format '{{.Repository}}:{{.Tag}}' | tail -n +4 | xargs -r docker rmi > /dev/null 2>&1 || true
