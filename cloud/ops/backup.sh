#!/usr/bin/env bash
# Consistent local backup of Nextcloud DB + config/data/apps/themes.
# Destination must be a separate, protected and preferably encrypted filesystem.
set -Eeuo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE="${RF983_CLOUD_ENV_FILE:-$ROOT/cloud/.env}"
COMPOSE=(docker compose --env-file "$ENV_FILE" -f "$ROOT/cloud/compose.yaml")

if [[ ! -f "$ENV_FILE" ]]; then
  echo "BLOCKED: cloud environment file is missing." >&2
  exit 1
fi
if [[ $# -ne 1 ]]; then
  echo "Usage: cloud/ops/backup.sh /absolute/path/to/backup-destination" >&2
  exit 2
fi
DEST="$1"
if [[ "$DEST" != /* ]]; then
  echo "BLOCKED: backup destination must be an absolute path." >&2
  exit 2
fi
mkdir -p "$DEST"
chmod 700 "$DEST"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP="$DEST/rf983-cloud-$STAMP"
mkdir -m 700 "$BACKUP"

maintenance_enabled=0
cleanup() {
  if [[ "$maintenance_enabled" -eq 1 ]]; then
    "${COMPOSE[@]}" exec -T nextcloud php occ maintenance:mode --off >/dev/null || {
      echo "WARNING: failed to disable Nextcloud maintenance mode; inspect the host." >&2
    }
  fi
}
trap cleanup EXIT INT TERM

"${COMPOSE[@]}" exec -T nextcloud php occ maintenance:mode --on >/dev/null
maintenance_enabled=1
"${COMPOSE[@]}" exec -T database sh -lc 'export MYSQL_PWD="$MARIADB_PASSWORD"; exec mariadb-dump --single-transaction --quick --lock-tables=false -u"$MARIADB_USER" "$MARIADB_DATABASE"' > "$BACKUP/database.sql"
"${COMPOSE[@]}" exec -T nextcloud tar -C /var/www/html -czf - config data custom_apps themes > "$BACKUP/nextcloud-files.tar.gz"
"${COMPOSE[@]}" exec -T nextcloud php occ maintenance:mode --off >/dev/null
maintenance_enabled=0
trap - EXIT INT TERM

(
  cd "$BACKUP"
  sha256sum database.sql nextcloud-files.tar.gz > SHA256SUMS
)
cat > "$BACKUP/README.txt" <<EOF
RF983 CLOUD backup
Created UTC: $STAMP
Contents: database.sql and Nextcloud config/data/custom_apps/themes archive.
Integrity: verify with sha256sum -c SHA256SUMS.
This backup is not encrypted by this script. Store only on a separately protected,
encrypted destination. Test restoration in an isolated environment before relying on it.
EOF
chmod 600 "$BACKUP"/*
echo "Backup created: $BACKUP"
echo "Verify: cd '$BACKUP' && sha256sum -c SHA256SUMS"
