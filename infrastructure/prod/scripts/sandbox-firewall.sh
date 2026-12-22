#!/usr/bin/env bash
# Python cells may use the internet, but not the private network (Postgres, other VMs), this VM, or its managed identity.
# Run it as root on every VM, after Docker has started. Running it again changes nothing.
#
# The rules are for the network bridge of the Python containers (apps/api/litebricks/sandbox/docker.py). They are gone
# after a reboot: start this script from systemd or cron (@reboot).
set -euo pipefail
bridge=lb-sandbox

add() { iptables -C "$@" 2>/dev/null || iptables -I "$@"; }

for private in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16 100.64.0.0/10; do
  add DOCKER-USER -i "$bridge" -d "$private" -j DROP
done
add INPUT -i "$bridge" -j DROP     # services of this VM, also on its public address
echo "Python cells cannot reach the private network"
