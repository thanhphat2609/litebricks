#!/usr/bin/env bash
# Put one version on the master VM and then on the worker VMs. The workflow .github/workflows/deploy.yml runs it.
#
#   SHA=<commit> SECRETS_JSON=... VARS_JSON=... [SKIP_BACKUP=true] bash infrastructure/prod/scripts/deploy.sh
#
# The image is built here, once, and copied over SSH: the VMs need no registry and no access to GitHub.
# When a step fails, the later ones do not run: the workers are only touched after the new master is healthy.
set -euo pipefail
cd "$(dirname "$0")/../../.."
scripts=infrastructure/prod/scripts
vm_dir=/opt/litebricks
image="litebricks:${SHA:?}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

on() { ssh -F "$work/ssh_config" "$@"; }

echo "::group::Check the settings"
python3 $scripts/render_env.py "$work" --image "$image"
for role in master worker; do
  # what release.sh adds on the VM; here only so that the file can be checked
  LB_VM=x DOCKER_GID=0 LB_PRIVATE_IP=127.0.0.1 LB_MASTER_IP=127.0.0.1 LB_SECRET_KEY_PATH=/dev/null \
    docker compose --env-file "$work/$role.env" -f infrastructure/prod/multi-vm/$role/docker-compose.yml config -q
done
mapfile -t vms < "$work/vms"
echo "::endgroup::"

echo "::group::Prepare the VMs"
setup="$(sha256sum < $scripts/vm-setup.sh | cut -d' ' -f1)"
for vm in "${vms[@]}"; do
  if [ "$(on "$vm" "cat $vm_dir/.vm-setup 2>/dev/null || true")" != "$setup" ]; then
    echo "$vm: running vm-setup.sh"
    # A file, not a pipe into bash: the installers inside read stdin and would eat the rest of the script.
    on "$vm" "cat > /tmp/vm-setup.sh" < $scripts/vm-setup.sh
    port="$(awk '$1 == "Port" { print $2 }' "$work/ssh_config")"
    on "$vm" "sudo SSH_PORT=$port bash /tmp/vm-setup.sh ${vm%%-*} && rm /tmp/vm-setup.sh && echo $setup > $vm_dir/.vm-setup"
  fi
  rsync -az --delete --exclude='.env*' -e "ssh -F $work/ssh_config" infrastructure/prod/ "$vm:$vm_dir/prod/"
  if [ "$vm" = master ]; then      # only the files; a person starts them for a demo
    rsync -az --delete --exclude=/.env -e "ssh -F $work/ssh_config" infrastructure/example-database "$vm:$vm_dir/"
  fi
  echo "$vm is ready"
done
echo "::endgroup::"

echo "::group::Image"
for vm in "${vms[@]}"; do
  if on "$vm" "docker image inspect $image" > /dev/null 2>&1; then
    echo "$vm has it already"
    continue
  fi
  docker image inspect "$image" > /dev/null 2>&1 \
    || docker build -q --pull -f infrastructure/docker/Dockerfile -t "$image" .
  docker save "$image" | gzip -1 | on "$vm" "docker load"
done
echo "::endgroup::"

release() { # vm, role, address of the master
  on "$1" "install -m 600 /dev/null $vm_dir/$2.env.new && cat > $vm_dir/$2.env.new" < "$work/$2.env"
  on "$1" "SKIP_BACKUP=${SKIP_BACKUP:-} bash $vm_dir/prod/scripts/release.sh $2 $1 $3" < "$work/secret.key"
}

# On Azure a VM knows only its private address, and that is the one the workers use.
master_ip="$(on master "ip -4 route get 1.1.1.1" | sed -n 's/.* src \([0-9.]*\).*/\1/p')"
[ -n "$master_ip" ] || { echo "::error::Cannot find the private address of the master"; exit 1; }
for vm in "${vms[@]}"; do
  echo "::group::Start $vm"
  release "$vm" "${vm%%-*}" "$master_ip"
  echo "::endgroup::"
done

if [ "${#vms[@]}" -gt 1 ]; then
  on master "bash $vm_dir/prod/scripts/check-workers.sh ${vms[*]:1}"
fi
echo "Deployed $SHA to ${vms[*]}"
