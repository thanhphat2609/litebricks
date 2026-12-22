#!/usr/bin/env bash
# Put the real values for the deploy into GitHub (docs/infrastructure/deploy.md). Run it where `gh` is signed in as
# someone who may change this repository's settings, and where `ssh` reaches the master:
#
#   bash infrastructure/prod/scripts/github-secrets.sh --host 20.1.2.3 --workers 10.0.1.11,10.0.1.12 \
#     --domain litebricks.westeurope.cloudapp.azure.com --email you@company.com --storage-account mylake \
#     --key ~/.ssh/litebricks_deploy --new-keys [--user azureuser] [--port 22] [--repo owner/name]
#
# --workers   the PRIVATE addresses of the worker VMs; leave it out when there are none
# --new-keys  makes the Postgres password and the key for saved passwords. Only the FIRST time: a running
#             installation does not work with new ones. They are also saved to a file in your home folder.
# Values go to GitHub through stdin and are not printed. This script does not switch deploys on.
set -euo pipefail

host="" workers="" domain="" email="" account="" key="" user=azureuser port=22 repo="" new=""
while [ $# -gt 0 ]; do
  case "$1" in
    --host) host="${2:?}"; shift 2 ;;
    --workers) workers="${2:?}"; shift 2 ;;
    --domain) domain="${2:?}"; shift 2 ;;
    --email) email="${2:?}"; shift 2 ;;
    --storage-account) account="${2:?}"; shift 2 ;;
    --key) key="${2:?}"; shift 2 ;;
    --user) user="${2:?}"; shift 2 ;;
    --port) port="${2:?}"; shift 2 ;;
    --repo) repo="${2:?}"; shift 2 ;;
    --new-keys) new=1; shift ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done
for name in host domain email account key; do
  [ -n "${!name}" ] || { echo "Missing: $name. See the top of this file" >&2; exit 2; }
done
ssh-keygen -y -P "" -f "$key" > /dev/null 2>&1 \
  || { echo "$key is not a private key without a passphrase (ssh-keygen -t ed25519 -N '' -f FILE)" >&2; exit 1; }
gh auth status > /dev/null 2>&1 || { echo "gh is not signed in: run gh auth login" >&2; exit 1; }
repo="${repo:-$(gh repo view --json nameWithOwner -q .nameWithOwner)}"
echo "Repository: $repo"

secret() { gh secret set "$1" --repo "$repo" > /dev/null && echo "  set secret   $1"; }
variable() { gh variable set "$1" --repo "$repo" --body "$2" > /dev/null && echo "  set variable $1"; }

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
ssh-keyscan -p "$port" "$host" 2> /dev/null > "$work/known_hosts" || true
[ -s "$work/known_hosts" ] || { echo "No answer from $host:$port. Is the VM up and SSH open?" >&2; exit 1; }
for w in ${workers//,/ }; do      # the workers have only a private address: ask the master to look
  ssh -i "$key" -p "$port" -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes \
    -o UserKnownHostsFile="$work/known_hosts" "$user@$host" "ssh-keyscan -p '$port' '$w' 2>/dev/null" > "$work/w" || true
  [ -s "$work/w" ] || { echo "The master gets no answer from $w:$port" >&2; exit 1; }
  cat "$work/w" >> "$work/known_hosts"
done
echo "Host keys. Compare the ones of $host with: ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub on the VM"
ssh-keygen -lf "$work/known_hosts" | sed 's/^/  /'

secret PROD_SSH_KNOWN_HOSTS < "$work/known_hosts"
secret PROD_SSH_PRIVATE_KEY < "$key"
printf '%s' "$host" | secret PROD_VM_HOST
printf '%s' "$user" | secret PROD_SSH_USER
printf '%s' "${workers:-none}" | secret PROD_WORKER_HOSTS
variable PROD_SSH_PORT "$port"
variable DOMAIN "$domain"
variable ACME_EMAIL "$email"
variable AZURE_STORAGE_ACCOUNT_NAME "$account"

if [ -n "$new" ]; then
  umask 077
  file="$HOME/litebricks-secrets-$(date +%Y%m%d-%H%M%S).env"
  password="$(openssl rand -hex 24)" fernet="$(openssl rand -base64 32 | tr '+/' '-_')"
  printf "POSTGRES_PASSWORD='%s'\nLITEBRICKS_SECRET_KEY='%s'\n" "$password" "$fernet" > "$file"
  printf '%s' "$password" | secret POSTGRES_PASSWORD
  printf '%s' "$fernet" | secret LITEBRICKS_SECRET_KEY
  echo "The new password and key are in $file. Put them in your password manager, then delete the file."
fi
echo "Done. When everything is ready: gh variable set PROD_DEPLOY_ENABLED --repo $repo --body true"
