#!/bin/sh
# Copy the app's verified daily backups to Cloudflare R2 (docs/hosting.md, "Off-site daily copies"), so a lost server
# or Oracle account does not take every restore point with it. Run by ca-mode-offsite.timer; needs
# docker-compose.litestream.yml in COMPOSE_FILE (its `offsite` tool service and the LITESTREAM_* keys in .env).
#   1. check every daily backup (codemode-<time>.sqlite3, never the -manual ones) with `scripts.backup verify`
#   2. copy the ones that pass to <bucket>/daily/ (files already there are skipped)
#   3. delete copies in daily/ older than OFFSITE_KEEP_DAYS (default 30)
# Only database files are copied, never the master key.
#   sh offsite-backups.sh             copy and prune
#   sh offsite-backups.sh --dry-run   say what it would copy and delete, change nothing
set -eu

cd "${CA_MODE_DEPLOY_DIR:-/srv/ca-mode/app}"
log() { echo "ca-mode-offsite: $*"; }

env_value() {
  [ -f .env ] || return 0
  sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*//p" .env | tail -n 1 |
    sed -e 's/[[:space:]]*$//' -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'$/\1/"
}

DRY_RUN=""
[ "${1:-}" = "--dry-run" ] && DRY_RUN="--dry-run"
BUCKET="${LITESTREAM_BUCKET:-$(env_value LITESTREAM_BUCKET)}"
KEEP_DAYS="${OFFSITE_KEEP_DAYS:-$(env_value OFFSITE_KEEP_DAYS)}"
KEEP_DAYS="${KEEP_DAYS:-30}"
[ -n "$BUCKET" ] || { log "set LITESTREAM_BUCKET in .env"; exit 1; }
case "$KEEP_DAYS" in ''|*[!0-9]*|0) log "OFFSITE_KEEP_DAYS must be a whole number of days, at least 1"; exit 1 ;; esac

# The daily backups, by name, as the app container sees them (the host folder is readable by uid 10001 only).
names=$(docker compose exec -T app sh -c 'cd /backups && ls codemode-*.sqlite3 2>/dev/null' | grep -v -- '-manual' || true)
[ -n "$names" ] || { log "no daily backups to copy yet"; exit 0; }

include=""
for name in $names; do
  if docker compose exec -T app python -m scripts.backup verify "/backups/$name" >/dev/null; then
    include="$include --include $name"
  else
    log "skipping $name: it failed verification"
    failed=1
  fi
done

if [ -n "$include" ]; then
  # shellcheck disable=SC2086 # $include is a list of --include flags
  docker compose run --rm --no-deps offsite copy $DRY_RUN $include /backups "r2:$BUCKET/daily"
fi
docker compose run --rm --no-deps offsite delete $DRY_RUN --min-age "${KEEP_DAYS}d" "r2:$BUCKET/daily"
log "done${DRY_RUN:+ (dry run: nothing changed)}"
[ -z "${failed:-}" ]
