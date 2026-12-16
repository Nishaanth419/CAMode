#!/bin/sh
# Keep asking Oracle Cloud for an Always Free Arm (Ampere A1) instance until one is free to create
# (docs/hosting.md: "Moving to an Always Free A1 instance"). Run it from your own computer with the `oci` CLI
# set up (`oci setup config`); it never runs on the server and never touches the running app.
#
# Only VM.Standard.A1.Flex inside the Always Free allowance is ever requested: at most 4 OCPUs and 24 GB of
# memory across every A1 instance in the compartment, and boot volumes within 200 GB in all. It counts what the
# compartment already has before asking, and refuses anything that would go over. It retries only when Oracle
# says it is out of capacity (or too many requests); any other error stops it.
#
#   OCI_COMPARTMENT_ID   the tenancy's root compartment (or the one the server lives in)
#   OCI_SUBNET_ID        the public subnet of the server's VCN (Networking > Virtual cloud networks)
#   OCI_IMAGE_ID         Canonical Ubuntu 24.04 for aarch64 (see docs/hosting.md for the lookup command)
#   OCI_AVAILABILITY_DOMAIN  e.g. "abcd:AP-HYDERABAD-1-AD-1"
#   OCI_SSH_KEY_FILE     public key to put on the instance (default ~/.ssh/id_ed25519.pub)
#   A1_OCPUS (2), A1_MEMORY_GB (12), A1_BOOT_GB (50), A1_NAME (ca-mode-a1), A1_RETRY_SECONDS (60)
#
#   sh deploy/oci-a1-retry.sh --dry-run            check the limits and print the request; create nothing
#   sh deploy/oci-a1-retry.sh --max-attempts 500   stop after 500 tries (default 1440, a day at 60 s)
set -u

FREE_OCPUS=4
FREE_MEMORY_GB=24
FREE_BOOT_GB=200
SHAPE=VM.Standard.A1.Flex

DRY_RUN=0
MAX_ATTEMPTS=1440
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    --max-attempts) MAX_ATTEMPTS="${2:-}"; shift ;;
    *) echo "usage: $0 [--dry-run] [--max-attempts N]" >&2; exit 2 ;;
  esac
  shift
done

fail() { echo "oci-a1-retry: $*" >&2; exit 1; }
whole() { case "$1" in ''|*[!0-9]*) return 1 ;; *) [ "$1" -gt 0 ] ;; esac; }

OCPUS="${A1_OCPUS:-2}"
MEMORY_GB="${A1_MEMORY_GB:-12}"
BOOT_GB="${A1_BOOT_GB:-50}"
NAME="${A1_NAME:-ca-mode-a1}"
RETRY_SECONDS="${A1_RETRY_SECONDS:-60}"
SSH_KEY_FILE="${OCI_SSH_KEY_FILE:-$HOME/.ssh/id_ed25519.pub}"

for name in A1_OCPUS:$OCPUS A1_MEMORY_GB:$MEMORY_GB A1_BOOT_GB:$BOOT_GB A1_RETRY_SECONDS:$RETRY_SECONDS \
            --max-attempts:$MAX_ATTEMPTS; do
  whole "${name#*:}" || fail "${name%%:*} must be a whole number above 0 (got '${name#*:}')"
done
[ "$OCPUS" -le "$FREE_OCPUS" ] || fail "A1_OCPUS=$OCPUS is above the Always Free $FREE_OCPUS OCPUs"
[ "$MEMORY_GB" -le "$FREE_MEMORY_GB" ] || fail "A1_MEMORY_GB=$MEMORY_GB is above the Always Free $FREE_MEMORY_GB GB"
# Oracle's smallest boot volume is 50 GB; a bigger one only eats into the 200 GB allowance.
[ "$BOOT_GB" -ge 50 ] || fail "A1_BOOT_GB must be at least 50 (Oracle's smallest boot volume)"
for var in OCI_COMPARTMENT_ID OCI_SUBNET_ID OCI_IMAGE_ID OCI_AVAILABILITY_DOMAIN; do
  eval "value=\${$var:-}"
  [ -n "$value" ] || fail "set $var (docs/hosting.md: \"Moving to an Always Free A1 instance\")"
done
[ -f "$SSH_KEY_FILE" ] || fail "no public key at $SSH_KEY_FILE (set OCI_SSH_KEY_FILE)"
command -v oci >/dev/null 2>&1 || fail "the oci CLI is not installed"

# What the compartment already uses, so the new instance keeps every A1 instance and boot volume inside the
# allowance together. Instances being terminated or already gone do not count.
number() { out=$("$@" 2>&1) || fail "could not read current usage: $out"; out=${out%%.*}; echo "${out:-0}"; }
LIVE="data[?shape=='$SHAPE' && \"lifecycle-state\"!='TERMINATED' && \"lifecycle-state\"!='TERMINATING']"
USED_OCPUS=$(number oci compute instance list --compartment-id "$OCI_COMPARTMENT_ID" --all \
  --query "sum($LIVE.\"shape-config\".ocpus)" --raw-output)
USED_MEMORY=$(number oci compute instance list --compartment-id "$OCI_COMPARTMENT_ID" --all \
  --query "sum($LIVE.\"shape-config\".\"memory-in-gbs\")" --raw-output)
USED_BOOT=$(number oci bv boot-volume list --compartment-id "$OCI_COMPARTMENT_ID" \
  --availability-domain "$OCI_AVAILABILITY_DOMAIN" --all \
  --query "sum(data[?\"lifecycle-state\"!='TERMINATED' && \"lifecycle-state\"!='TERMINATING'].\"size-in-gbs\")" \
  --raw-output)
echo "oci-a1-retry: in use: $USED_OCPUS A1 OCPUs, $USED_MEMORY GB A1 memory, $USED_BOOT GB boot volumes"
[ $((USED_OCPUS + OCPUS)) -le "$FREE_OCPUS" ] ||
  fail "$USED_OCPUS A1 OCPUs in use + $OCPUS would pass the free $FREE_OCPUS; lower A1_OCPUS"
[ $((USED_MEMORY + MEMORY_GB)) -le "$FREE_MEMORY_GB" ] ||
  fail "$USED_MEMORY GB A1 memory in use + $MEMORY_GB would pass the free $FREE_MEMORY_GB GB; lower A1_MEMORY_GB"
[ $((USED_BOOT + BOOT_GB)) -le "$FREE_BOOT_GB" ] ||
  fail "$USED_BOOT GB of boot volumes + $BOOT_GB would pass the free $FREE_BOOT_GB GB; lower A1_BOOT_GB or delete a volume"

set -- oci compute instance launch \
  --compartment-id "$OCI_COMPARTMENT_ID" --availability-domain "$OCI_AVAILABILITY_DOMAIN" \
  --shape "$SHAPE" --shape-config "{\"ocpus\": $OCPUS, \"memoryInGBs\": $MEMORY_GB}" \
  --image-id "$OCI_IMAGE_ID" --subnet-id "$OCI_SUBNET_ID" --assign-public-ip true \
  --boot-volume-size-in-gbs "$BOOT_GB" --display-name "$NAME" \
  --ssh-authorized-keys-file "$SSH_KEY_FILE" --query 'data.id' --raw-output

if [ "$DRY_RUN" -eq 1 ]; then
  echo "oci-a1-retry: dry run, would send:"
  printf ' %s' "$@"; echo
  exit 0
fi

attempt=1
while :; do
  if out=$("$@" 2>&1); then
    echo "oci-a1-retry: created $NAME ($OCPUS OCPUs, $MEMORY_GB GB, ${BOOT_GB} GB boot) on attempt $attempt: $out"
    exit 0
  fi
  case "$out" in
    *"Out of host capacity"*|*"out of host capacity"*|*TooManyRequests*|*"Too many requests"*)
      echo "oci-a1-retry: attempt $attempt/$MAX_ATTEMPTS: no capacity yet" ;;
    *) fail "attempt $attempt stopped on an error that retrying will not fix: $out" ;;
  esac
  [ "$attempt" -lt "$MAX_ATTEMPTS" ] || fail "no capacity after $MAX_ATTEMPTS attempts; run it again later"
  attempt=$((attempt + 1))
  sleep "$RETRY_SECONDS"
done
