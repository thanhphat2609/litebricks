#!/usr/bin/env bash
# Create the GitHub secrets and variables the deploy workflow needs (docs/adr/0005), with PLACEHOLDER values.
# Run it once, where `gh` is signed in as someone who can change this repository's settings:
#
#   bash infrastructure/prod/scripts/github-placeholders.sh [--repo owner/name] [--dry-run]
#
# - Names that already exist are kept, so running it again never overwrites a real value.
# - PROD_DEPLOY_ENABLED is "false": nothing can deploy with placeholder values.
# - Put in the real values with github-secrets.sh, or in Settings > Secrets and variables > Actions.
set -euo pipefail

repo="" dry=""
while [ $# -gt 0 ]; do
  case "$1" in
    --repo) repo="${2:?--repo needs owner/name}"; shift 2 ;;
    --dry-run) dry=1; shift ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

secrets=(
  PROD_VM_HOST=placeholder.invalid
  PROD_WORKER_HOSTS=placeholder.invalid
  POSTGRES_PASSWORD=placeholder
  PROD_SSH_USER=azureuser
  PROD_SSH_PRIVATE_KEY=placeholder
  PROD_SSH_KNOWN_HOSTS=placeholder
  LITEBRICKS_SECRET_KEY=placeholder
  GOOGLE_CLIENT_ID=placeholder
  GOOGLE_CLIENT_SECRET=placeholder
)
variables=(
  DOMAIN=litebricks.example.com
  ACME_EMAIL=ops@example.com
  LITEBRICKS_ADMIN_EMAIL=admin@example.com
  LITEBRICKS_ALLOWED_EMAILS=admin@example.com
  LITEBRICKS_STORAGE_URI=az://litebricks
  AZURE_STORAGE_ACCOUNT_NAME=placeholder
  PROD_SSH_PORT=22
  PROD_DEPLOY_ENABLED=false
)

if [ -n "$dry" ]; then
  printf 'secret    %s\n' "${secrets[@]}"
  printf 'variable  %s\n' "${variables[@]}"
  exit 0
fi

command -v gh >/dev/null || { echo "gh is not installed: https://cli.github.com" >&2; exit 1; }
gh auth status >/dev/null 2>&1 || { echo "gh is not signed in: run gh auth login" >&2; exit 1; }
repo="${repo:-$(gh repo view --json nameWithOwner -q .nameWithOwner)}"
echo "Repository: $repo"

put() { # kind, NAME=value, existing names
  local name="${2%%=*}" value="${2#*=}"
  if grep -qx "$name" <<<"$3"; then
    echo "  kept $1 $name (already set)"
  else
    printf '%s' "$value" | gh "$1" set "$name" --repo "$repo" >/dev/null
    echo "  set  $1 $name"
  fi
}
have="$(gh secret list --repo "$repo" --json name -q '.[].name')"
for item in "${secrets[@]}"; do put secret "$item" "$have"; done
have="$(gh variable list --repo "$repo" --json name -q '.[].name')"
for item in "${variables[@]}"; do put variable "$item" "$have"; done
echo "Done. Deploys stay off until PROD_DEPLOY_ENABLED is true."
