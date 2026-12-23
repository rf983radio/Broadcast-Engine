#!/usr/bin/env bash
# Consistent, atomic local backup of Nextcloud DB + config/data/apps/themes.
# Destination must be a separate, protected and preferably encrypted filesystem.
set -Eeuo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
ENV_FILE="${RF983_CLOUD_ENV_FILE:-$ROOT/cloud/.env}"
COMPOSE=(docker compose --env-file "$ENV_FILE" -f "$ROOT/cloud/compose.yaml")

if [[ ! -f "$ENV_FILE" || -L "$ENV_FILE" ]]; then
  echo "BLOCKED: cloud environment file must be a regular, non-symlink file." >&2
  exit 1
fi
ENV_MODE="$(stat -c '%a' "$ENV_FILE")"
if (( (8#$ENV_MODE & 077) != 0 )); then
  echo "BLOCKED: cloud environment file permissions are too broad; require owner-only access." >&2
  exit 1
fi
if [[ $# -ne 1 ]]; then
  echo "Usage: cloud/ops/backup.sh /absolute/path/to/backup-destination" >&2
  exit 2
fi
DEST="$1"
if [[ "$DEST" != /* || -L "$DEST" ]]; then
  echo "BLOCKED: backup destination must be an absolute, non-symlink path." >&2
  exit 2
fi
mkdir -p -m 700 -- "$DEST"
DEST="$(realpath -e -- "$DEST")"
ROOT_REAL="$(realpath -e -- "$ROOT")"
case "$DEST/" in
  "$ROOT_REAL/"*)
    echo "BLOCKED: backup destination must not be inside the source checkout." >&2
    exit 2
    ;;
esac
ROOT_DEVICE="$(stat -c '%d' "$ROOT_REAL")"
DEST_DEVICE="$(stat -c '%d' "$DEST")"
if [[ "$ROOT_DEVICE" == "$DEST_DEVICE" ]]; then
  echo "BLOCKED: backup destination must be mounted on a different filesystem from the source checkout." >&2
  exit 1
fi
DEST_INFO="$(stat -c '%u %a' "$DEST")"
read -r DEST_UID DEST_MODE <<< "$DEST_INFO"
if [[ "$DEST_UID" != "$(id -u)" ]] || (( (8#$DEST_MODE & 077) != 0 )); then
  echo "BLOCKED: backup destination must be owned by this operator and owner-only (0700 or stricter)." >&2
  exit 1
fi
if ! command -v flock >/dev/null 2>&1; then
  echo "BLOCKED: flock is required to prevent concurrent backup runs." >&2
  exit 1
fi
exec 9>"$DEST/.rf983-cloud-backup.lock"
chmod 600 "$DEST/.rf983-cloud-backup.lock"
if ! flock -n 9; then
  echo "BLOCKED: another RF983 CLOUD backup is already running." >&2
  exit 1
fi

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP="$DEST/rf983-cloud-$STAMP"
if [[ -e "$BACKUP" || -L "$BACKUP" ]]; then
  echo "BLOCKED: backup destination for this timestamp already exists." >&2
  exit 1
fi
BACKUP_TMP="$(mktemp -d "$DEST/.rf983-cloud-$STAMP.partial.XXXXXX")"
chmod 700 "$BACKUP_TMP"
AUDIT_PATH="${RF983_CLOUD_AUDIT_PATH:-/var/lib/rf983-cloud/audit/events.jsonl}"

maintenance_enabled=0
cleanup() {
  local result=$?
  if [[ "$maintenance_enabled" -eq 1 ]]; then
    "${COMPOSE[@]}" exec -T nextcloud php occ maintenance:mode --off >/dev/null || {
      echo "WARNING: failed to disable Nextcloud maintenance mode; inspect the host immediately." >&2
      result=1
    }
    maintenance_enabled=0
  fi
  if [[ -n "${BACKUP_TMP:-}" && -d "$BACKUP_TMP" ]]; then
    rm -rf -- "$BACKUP_TMP"
  fi
  return "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Mark cleanup required before the command to cover interruption immediately after enabling.
maintenance_enabled=1
"${COMPOSE[@]}" exec -T nextcloud php occ maintenance:mode --on >/dev/null
"${COMPOSE[@]}" exec -T database sh -lc 'export MYSQL_PWD="$MARIADB_PASSWORD"; exec mariadb-dump --single-transaction --quick --lock-tables=false -u"$MARIADB_USER" "$MARIADB_DATABASE"' > "$BACKUP_TMP/database.sql"
"${COMPOSE[@]}" exec -T nextcloud tar -C /var/www/html -czf - config data custom_apps themes > "$BACKUP_TMP/nextcloud-files.tar.gz"
"${COMPOSE[@]}" exec -T nextcloud php occ maintenance:mode --off >/dev/null
maintenance_enabled=0

# Preserve the Control API audit trail when the API has been configured and has emitted events.
# The audit file is optional before API activation; if present, it must be a private regular file.
CHECKSUM_FILES=(database.sql nextcloud-files.tar.gz)
if [[ -e "$AUDIT_PATH" || -L "$AUDIT_PATH" ]]; then
  if [[ ! -f "$AUDIT_PATH" || -L "$AUDIT_PATH" ]]; then
    echo "BLOCKED: configured Control API audit path is not a regular file." >&2
    exit 1
  fi
  AUDIT_INFO="$(stat -c '%a %s' "$AUDIT_PATH")"
  read -r AUDIT_MODE AUDIT_SIZE <<< "$AUDIT_INFO"
  if (( (8#$AUDIT_MODE & 077) != 0 )) || (( AUDIT_SIZE > 16777216 )); then
    echo "BLOCKED: Control API audit file permissions or size are unsafe." >&2
    exit 1
  fi
  cp -- "$AUDIT_PATH" "$BACKUP_TMP/control-api-audit.jsonl"
  chmod 600 "$BACKUP_TMP/control-api-audit.jsonl"
  CHECKSUM_FILES+=(control-api-audit.jsonl)
fi
(
  cd "$BACKUP_TMP"
  sha256sum "${CHECKSUM_FILES[@]}" > SHA256SUMS
)
cat > "$BACKUP_TMP/README.txt" <<EOF
RF983 CLOUD backup
Created UTC: $STAMP
Contents: database.sql and Nextcloud config/data/custom_apps/themes archive; optional Control API audit JSONL when present.
Integrity: verify with sha256sum -c SHA256SUMS.
This backup is not encrypted by this script. Store only on a separately protected,
encrypted RF983-controlled destination. Test restoration in an isolated environment.
EOF
chmod 600 "$BACKUP_TMP"/*
# Publish only a complete backup. The temporary and final directories share one filesystem.
mv -- "$BACKUP_TMP" "$BACKUP"
BACKUP_TMP=""
echo "Backup published: $BACKUP"
echo "Verify: bash cloud/ops/verify-backup.sh '$BACKUP'"
