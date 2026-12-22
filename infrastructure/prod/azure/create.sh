#!/usr/bin/env bash
# Create the VMs, the network and the storage account in Azure, or change them. Guide: docs/infrastructure/azure.md
# Run it in the Azure Cloud Shell, or where `az` is signed in (az login):
#
#   bash infrastructure/prod/azure/create.sh --name mylake --location westeurope --key ~/.ssh/litebricks_deploy \
#     [--workers 1] [--master-size Standard_D4as_v5] [--worker-size Standard_D8as_v5] [--group litebricks] [--yes]
#
# It shows what will be created or changed, and asks before it does anything. THE VMS COST MONEY WHILE THEY RUN.
# To change something, run it again with ALL the options. Fewer --workers deletes no VM: do that in the portal.
set -euo pipefail
name="" location="" key="" group=litebricks yes=""
options=()
while [ $# -gt 0 ]; do
  case "$1" in
    --name) name="${2:?}"; shift 2 ;;
    --location) location="${2:?}"; shift 2 ;;
    --key) key="${2:?}"; shift 2 ;;
    --group) group="${2:?}"; shift 2 ;;
    --workers) options+=("workers=${2:?}"); shift 2 ;;
    --master-size) options+=("masterSize=${2:?}"); shift 2 ;;
    --worker-size) options+=("workerSize=${2:?}"); shift 2 ;;
    --yes) yes=1; shift ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done
for needed in name location key; do
  [ -n "${!needed}" ] || { echo "Missing: --$needed. See the top of this file" >&2; exit 2; }
done
[[ "$name" =~ ^[a-z][a-z0-9]{2,15}$ ]] \
  || { echo "--name: 3 to 16 small letters and digits, a letter first" >&2; exit 2; }
[ -f "$key.pub" ] || { echo "No $key.pub. Make a key: ssh-keygen -t ed25519 -N '' -f $key" >&2; exit 1; }
command -v az > /dev/null || { echo "az is not installed. The Azure Cloud Shell has it: https://shell.azure.com" >&2; exit 1; }
az account show --query "join('', ['Subscription: ', name])" -o tsv || { echo "Sign in first: az login" >&2; exit 1; }

deployment=(--resource-group "$group" --template-file "$(dirname "$0")/main.bicep"
  --parameters "name=$name" "sshPublicKey=$(cat "$key.pub")" "${options[@]}")

for provider in Compute Network Storage ManagedIdentity; do
  az provider register --namespace "Microsoft.$provider" --wait
done
# an empty group costs nothing, and without it Azure cannot say what it would do
az group create --name "$group" --location "$location" --output none
az deployment group what-if "${deployment[@]}"

if [ -z "$yes" ]; then
  read -r -p "Create or change this? It costs money from now on. Type yes: " answer
  [ "$answer" = yes ] || { echo "Nothing was created, except the empty group $group"; exit 1; }
fi
echo "This takes some minutes..."
az deployment group create --name litebricks "${deployment[@]}" --output none
result() { az deployment group show -g "$group" -n litebricks --query "properties.outputs.$1.value" -o tsv; }
workers="$(result workerAddresses)"

cat <<TEXT

Done. Next, put the values into GitHub, where gh is signed in and with your own email address.
Wait a minute first: the VMs are still starting. Leave --new-keys out if you did this before.

bash infrastructure/prod/scripts/github-secrets.sh --host $(result masterAddress)${workers:+ --workers $workers} \\
  --domain $(result domain) --storage-account $(result storageAccount) \\
  --key $key --email YOU@COMPANY.COM --new-keys
TEXT
