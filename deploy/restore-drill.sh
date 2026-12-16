#!/bin/sh
# Restore drill for the Litestream replica (docs/hosting.md, "Continuous replication (Litestream)"). Changes nothing
# the app uses:
#   1. restore the newest replica from R2 into a new temporary folder (never over /srv/ca-mode/data)
#   2. check it with `scripts.backup verify` (SQLite integrity check, CA Mode's tables, row counts) next to the live
#      database's counts
#   3. start a throwaway app container on the copy with no network (it cannot reach INDmoney, refresh a token or
#      answer anyone), the master key mounted read-only, no snapshots and no backups, and wait for /healthz and
#      /readyz
#   4. remove the container and the copy
# Run it on the server, as the user that runs Docker:  sh restore-drill.sh   (exit status 0 means it passed)
set -eu

cd "${CA_MODE_DEPLOY_DIR:-/srv/ca-mode/app}"
log() { echo "restore-drill: $*"; }

# A value from .env (Compose's file), the same way deploy/update.sh reads it.
env_value() {
  [ -f .env ] || return 0
  sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*//p" .env | tail -n 1 |
    sed -e 's/[[:space:]]*$//' -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'$/\1/"
}

HOME_DIR="${CA_MODE_HOME:-$(env_value CA_MODE_HOME)}"
HOME_DIR="${HOME_DIR:-/srv/ca-mode}"
IMAGE="${CA_MODE_DRILL_IMAGE:-ca-mode:current}"
NAME=ca-mode-restore-drill

docker compose config --services | grep -qx litestream ||
  { log "no litestream service: add docker-compose.litestream.yml to COMPOSE_FILE in .env"; exit 1; }

work=$(mktemp -d "${TMPDIR:-/tmp}/ca-mode-drill.XXXXXX")
cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; rm -rf "$work"; }
trap cleanup EXIT INT TERM
# The containers run as uid 10001, like the data folder.
if [ "$(id -u)" = 0 ]; then chown 10001:10001 "$work"; else chmod 777 "$work"; fi

log "restoring the newest replica into $work"
docker compose run --rm --no-deps -v "$work:/restore" litestream \
  restore -config /etc/litestream.yml -o /restore/codemode.sqlite3 /data/codemode.sqlite3

log "checking the restored copy"
docker run --rm -v "$work:/restore" "$IMAGE" python -m scripts.backup verify /restore/codemode.sqlite3
printf 'restore-drill: live database for comparison: '
docker compose exec -T app python -m scripts.backup verify /app/.data/codemode.sqlite3 || true

log "starting a throwaway app on the copy (no network)"
docker run -d --name "$NAME" --network none --env-file app.env \
  -e SNAPSHOT_SCHEDULER_ENABLED=false -e BACKUP_ENABLED=false \
  -e APP_DATA_DIR=/app/.data -e APP_MASTER_KEY_FILE=/run/ca-mode/master.key \
  -v "$work:/app/.data" -v "$HOME_DIR/key:/run/ca-mode:ro" "$IMAGE" >/dev/null

probe='import sys, urllib.request
for path in ("/healthz", "/readyz"):
    print(path, urllib.request.urlopen("http://localhost:8080" + path, timeout=5).read().decode())'
for _ in $(seq 1 30); do
  if docker exec "$NAME" python -c "$probe" 2>/dev/null; then
    log "passed: the replica restores, verifies and serves"
    exit 0
  fi
  sleep 2
done
docker logs --tail 30 "$NAME" >&2 || true
log "FAILED: the throwaway app did not become healthy within 60 seconds"
exit 1
