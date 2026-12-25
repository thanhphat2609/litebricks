#!/usr/bin/env bash
# Look inside the storage account: which folders and Delta tables LiteBricks wrote. It only reads.
# Run it in the Azure Cloud Shell, or where `az` is signed in (az login). Guide: docs/infrastructure/azure.md
#
#   bash infrastructure/prod/azure/check-storage.sh [--group litebricks] [--account NAME] [--container litebricks]
#
#   --allow-me   first give yourself the right to READ the files. Needed once: also the owner of the subscription
#                may not read them without it.
set -euo pipefail
group=litebricks account="" container=litebricks allow=""
while [ $# -gt 0 ]; do
  case "$1" in
    --group) group="${2:?}"; shift 2 ;;
    --account) account="${2:?}"; shift 2 ;;
    --container) container="${2:?}"; shift 2 ;;
    --allow-me) allow=1; shift ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done
command -v az > /dev/null || { echo "az is not installed. The Azure Cloud Shell has it: https://shell.azure.com" >&2; exit 1; }

if [ -z "$account" ]; then
  account="$(az storage account list -g "$group" --query "[].name" -o tsv)"
  [ "$(wc -w <<< "$account")" = 1 ] \
    || { echo "Not exactly one storage account in the group $group. Add --account NAME. Found: ${account:-none}" >&2; exit 1; }
fi

if [ -n "$allow" ]; then
  az role assignment create --role "Storage Blob Data Reader" --assignee-principal-type User --output none \
    --assignee-object-id "$(az ad signed-in-user show --query id -o tsv)" \
    --scope "$(az storage account show -n "$account" --query id -o tsv)"
  echo "You may now read the files in $account. Azure can need some minutes before it works."
fi

files="$(mktemp)"
trap 'rm -f "$files"' EXIT
az storage blob list --auth-mode login --account-name "$account" --container-name "$container" --num-results "*" \
  --query "[].[name, properties.contentLength, properties.lastModified]" -o tsv > "$files" \
  || { echo "Cannot read $container in $account. No permission? Run this once with --allow-me, then wait some minutes" >&2; exit 1; }

echo "Storage account $account, container $container"
[ -s "$files" ] || { echo "It is empty: LiteBricks has written nothing yet."; exit 0; }

echo
awk -F '\t' '
  { split($1, part, "/"); n[part[1]]++; size[part[1]] += $2 }
  END { for (f in n) printf "%-28s %7d files %10.1f MB\n", f, n[f], size[f] / 1e6 }
' "$files" | sort

echo
echo "Delta tables (catalog.schema.table). The version is the one in DESCRIBE HISTORY:"
awk -F '\t' '
  match($1, /catalogs\/[^\/]+\/[^\/]+\/[^\/]+\//) {
    table = substr($1, RSTART + 9, RLENGTH - 10); gsub("/", ".", table)
    rest = substr($1, RSTART + RLENGTH)
    if (rest ~ /^_delta_log\/[0-9]+\.json$/) {
      v = substr(rest, 12) + 0
      if (!(table in version) || v > version[table]) { version[table] = v; changed[table] = substr($3, 1, 16) }
    } else if (rest ~ /\.parquet$/ && rest !~ /^_/) { n[table]++; size[table] += $2 }
  }
  END {
    for (t in version)
      printf "%-44s version %4d %5d files %10.1f MB   %s UTC\n", t, version[t], n[t], size[t] / 1e6, changed[t]
  }
' "$files" | sort
