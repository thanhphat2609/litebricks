#!/usr/bin/env bash
# Prepare an Ubuntu or Debian VM. The deploy runs it on a new VM, and again when this file changes. By hand:
#   sudo SSH_PORT=22 bash vm-setup.sh master|worker
# It installs Docker and rsync, and lets only SSH in (on the master also 80 and 443). Docker opens its published ports
# itself: that is Postgres, on the master's private address. Keep 5432 closed for the internet in the Azure rules.
set -euo pipefail
role="${1:?usage: vm-setup.sh master|worker}"
user="${SUDO_USER:-}"
export DEBIAN_FRONTEND=noninteractive
wait=(-o DPkg::Lock::Timeout=300)      # a new VM may still be installing its own updates
apt-get "${wait[@]}" update -q
apt-get "${wait[@]}" install -y -q ca-certificates curl iptables rsync ufw
if ! command -v docker > /dev/null; then
  curl -fsSL https://get.docker.com -o /tmp/get-docker.sh
  sh /tmp/get-docker.sh
  rm /tmp/get-docker.sh
fi
systemctl enable --now docker

mkdir -p /opt/litebricks /etc/litebricks
if [ -n "$user" ] && [ "$user" != root ]; then
  usermod -aG docker "$user"
  chown "$user": /opt/litebricks
fi

ufw allow "${SSH_PORT:-22}/tcp"
if [ "$role" = master ]; then ufw allow 80/tcp && ufw allow 443/tcp; fi
ufw --force enable
