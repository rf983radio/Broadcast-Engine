# RF983 CLOUD operations runbook

## Preflight

From the repository root:

```sh
cp cloud/.env.example cloud/.env
chmod 600 cloud/.env
# Generate unique values locally; never paste secrets into chat or commit them.
python3 cloud/ops/preflight.py --skip-compose
python3 cloud/ops/preflight.py
```

The full preflight checks required values, rejects obvious placeholders, rejects reused database/root passwords, checks Unix env-file permissions and asks Docker Compose to validate the configuration quietly. It does not contact or certify a production host.

On Windows, run the full stack from WSL2. Keep the repository and Docker Compose working directory in WSL2. The permission check is skipped on native Windows because POSIX mode bits do not represent Windows ACLs; protect the env file with Windows account ACLs.

## Start and inspect

```sh
docker compose --env-file cloud/.env -f cloud/compose.yaml up -d
docker compose --env-file cloud/.env -f cloud/compose.yaml ps
docker compose --env-file cloud/.env -f cloud/compose.yaml logs --tail=100 nextcloud
```

Complete the Nextcloud setup wizard on the local instance. The Compose stack includes a dedicated background cron service. After configuring the real HTTPS reverse proxy, apply the hostname and Redis locking baseline with `bash cloud/ops/configure-nextcloud.sh cloud.example.invalid https://cloud.example.invalid`. Review trusted proxy IPs separately before public exposure.

## Backup

Use an absolute destination on a separate protected filesystem (not a directory inside a Docker volume):

```sh
bash cloud/ops/backup.sh /mnt/rf983-backups
bash cloud/ops/verify-backup.sh /mnt/rf983-backups/rf983-cloud-YYYYMMDDTHHMMSSZ
```

The script enables Nextcloud maintenance mode, dumps MariaDB and archives Nextcloud config/data/apps/themes, then writes SHA-256 checksums. It disables maintenance mode on normal completion and attempts cleanup on failure. Protect the destination and encrypt it at rest using an RF983-controlled storage mechanism. The script does not upload backups anywhere and does not encrypt them.

## Restore policy

There is deliberately no automatic in-place restore command. Restore is a high-impact operation and must be rehearsed on an isolated, empty test instance using the matching Nextcloud version. Restore the database and matching files/config as a coordinated set, run `occ maintenance:repair`, verify database integrity and user/file access, then compare checksums. Never overwrite the only production copy. Record operator, timestamp, source backup ID and test result without recording secrets.

## Limits

- A local backup on the same physical disk is not disaster recovery.
- A checksum detects changes but does not authenticate the backup or encrypt it.
- Successful backup creation is not successful restore.
- Capacity/backup dashboards must remain "unknown" until real host metrics and restore evidence are connected.


## Control API operations (opt-in)

The API is not started by Compose and must not be exposed directly. After review, run it as a
dedicated unprivileged Linux service account with a protected environment file, a private
audit directory (0700), audit file (0600), and loopback-only listener. Configure the RF983
reverse proxy to expose only reviewed read routes over HTTPS; keep admin audit access on a
restricted operator network. Do not place tokens in command-line arguments or shell history.

- `GET /health/live` is process liveness only.
- `GET /health/ready` reports readiness only when Compose, local Nextcloud and configured
  data storage diagnostics pass.
- `GET /v1/inventory` is a repository-declared inventory, not cloud-provider discovery.
- `GET /v1/diagnostics` provides sanitized service and capacity checks.
- `GET /v1/audit?limit=50` is admin-only and returns redacted recent API access events.

Audit capacity is bounded. At 16 MiB, protected API requests fail closed until an operator
archives the evidence using the approved retention procedure. Do not delete audit records
without a documented retention decision. Include the audit directory in the protected backup
set before enabling the API.
