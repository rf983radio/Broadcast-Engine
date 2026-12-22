#!/usr/bin/env bash
set -Eeuo pipefail
if [[ $# -ne 1 || ! -d "$1" ]]; then
  echo "Usage: cloud/ops/verify-backup.sh /path/to/rf983-cloud-backup" >&2
  exit 2
fi
BACKUP="$(cd "$1" && pwd)"
for required in database.sql nextcloud-files.tar.gz SHA256SUMS; do
  if [[ ! -s "$BACKUP/$required" ]]; then
    echo "FAIL: missing or empty backup component: $required" >&2
    exit 1
  fi
done
(cd "$BACKUP" && sha256sum --check --strict SHA256SUMS)
echo "PASS: backup component checksums match. This does not prove restore success."
