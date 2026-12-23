#!/usr/bin/env bash
set -Eeuo pipefail
if [[ $# -ne 1 || ! -d "$1" || -L "$1" ]]; then
  echo "Usage: cloud/ops/verify-backup.sh /path/to/rf983-cloud-backup" >&2
  exit 2
fi
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
BACKUP="$(cd "$1" && pwd -P)"
python3 "$ROOT/cloud/ops/restore_rehearsal.py" "$BACKUP" --verify-only
