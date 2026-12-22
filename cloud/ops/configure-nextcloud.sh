#!/usr/bin/env bash
# Apply post-install hardening settings after an operator configures the HTTPS proxy.
set -Eeuo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE="${RF983_CLOUD_ENV_FILE:-$ROOT/cloud/.env}"
COMPOSE=(docker compose --env-file "$ENV_FILE" -f "$ROOT/cloud/compose.yaml")

if [[ ! -f "$ENV_FILE" ]]; then
  echo "BLOCKED: cloud environment file is missing." >&2
  exit 1
fi
if [[ $# -ne 2 ]]; then
  echo "Usage: cloud/ops/configure-nextcloud.sh cloud.example.invalid https://cloud.example.invalid" >&2
  exit 2
fi
DOMAIN="$1"
PUBLIC_URL="$2"
if [[ ! "$DOMAIN" =~ ^[A-Za-z0-9.-]+$ || "$DOMAIN" == .* || "$DOMAIN" == *..* ]]; then
  echo "BLOCKED: provide a DNS hostname only (no scheme, path, port or wildcard)." >&2
  exit 2
fi
if [[ ! "$PUBLIC_URL" =~ ^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?/?$ ]]; then
  echo "BLOCKED: public URL must be HTTPS with a hostname and optional port only." >&2
  exit 2
fi

"${COMPOSE[@]}" exec -T nextcloud php occ config:system:set trusted_domains 1 --value="$DOMAIN"
"${COMPOSE[@]}" exec -T nextcloud php occ config:system:set overwrite.cli.url --value="$PUBLIC_URL"
"${COMPOSE[@]}" exec -T nextcloud php occ config:system:set overwriteprotocol --value=https
"${COMPOSE[@]}" exec -T nextcloud php occ config:system:set memcache.local --value='\OC\Memcache\APCu'
"${COMPOSE[@]}" exec -T nextcloud php occ config:system:set memcache.locking --value='\OC\Memcache\Redis'
"${COMPOSE[@]}" exec -T nextcloud php occ config:system:set redis host --value=redis
"${COMPOSE[@]}" exec -T nextcloud php occ config:system:set redis port --type=integer --value=6379
"${COMPOSE[@]}" exec -T nextcloud php occ config:system:set default_phone_region --value=IN

echo "Nextcloud base settings applied. Configure trusted proxy IPs and verify HTTPS at the reverse proxy before public exposure."
