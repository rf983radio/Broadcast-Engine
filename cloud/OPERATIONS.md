# RF983 CLOUD operations runbook

## Preflight

From the repository root:

```sh
cp cloud/.env.example cloud/.env
chmod 600 cloud/.env
# Generate unique values locally; never paste secrets into chat or commit them.
python3 cloud/ops/preflight.py --skip-compose
python3 cloud/ops/preflight.py
# Production release gate: all resolved images must be digest-pinned.
python3 cloud/ops/preflight.py --production
```

The full preflight checks required values, rejects obvious placeholders, rejects reused database/root passwords, rejects symlinked/non-regular/hard-linked env files, checks Unix env-file permissions and asks Docker Compose to validate the configuration quietly. It does not contact or certify a production host.

Before a production release, run `python3 cloud/ops/preflight.py --production`. This resolves the Compose model to JSON and requires every service image to be referenced by an immutable `@sha256:` digest. The repository intentionally does not invent or commit upstream image digests: the operator must resolve, review and pin the exact versions for the target host before release. Production mode cannot be combined with `--skip-compose`. The command validates configuration only; it does not pull images, start services or deploy anything.

The point-in-time release-readiness diagnostic also loads the same `cloud/.env` explicitly when inspecting Compose service state. It refuses to run that status command if the environment file is missing or is a symlink, and never includes secret values in its command arguments or status output.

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

The script requires an owner-only environment file and an owner-only destination directory outside the source checkout. It uses an exclusive lock to prevent concurrent runs, enables Nextcloud maintenance mode, dumps MariaDB and archives Nextcloud config/data/apps/themes. It writes checksums and a README into a private temporary directory, then atomically renames the complete set into its final timestamped name. On failure it attempts to disable maintenance mode and removes the unpublished partial directory. A failed maintenance-mode cleanup is a host-level incident and must be checked before resuming service.

The backup destination must be a separate, protected filesystem (not merely a different directory on the same disk) and encrypted at rest using an RF983-controlled storage mechanism. The script refuses to use the same filesystem device as the source checkout. When the Control API audit file exists at `RF983_CLOUD_AUDIT_PATH` (default `/var/lib/rf983-cloud/audit/events.jsonl`), the backup includes it as a separate checksummed component; the audit component is optional before API activation. The script does not upload backups anywhere and does not encrypt them. Keep the backup repository inaccessible to the public web/API service.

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


## Backup verification and isolated restore rehearsal

First verify the backup without writing to the host:

```sh
bash cloud/ops/verify-backup.sh /mnt/rf983-backups/rf983-cloud-YYYYMMDDTHHMMSSZ
```

This verifies the exact expected checksum manifest and directory contents (including the private README metadata file), file types and permissions, backup age, SQL dump and archive checksums, and the tar archive's complete path/type/size policy. It rejects absolute paths, traversal, duplicate entries, symlinks, hardlinks, devices, FIFOs, unexpected top-level directories and oversized archives. It does not execute SQL or invoke Docker.

For an isolated staging rehearsal, choose a new absolute directory on a protected filesystem with an owner-only parent:

```sh
python3 cloud/ops/restore_rehearsal.py \
  /mnt/rf983-backups/rf983-cloud-YYYYMMDDTHHMMSSZ \
  /mnt/rf983-restore-test/staging-YYYYMMDDTHHMMSSZ
```

The tool creates a new mode-0700 staging directory, copies the verified SQL dump and optional Control API audit JSONL with mode 0600, and extracts only regular files/directories into a normalized tree with owner-only permissions. It never follows archive links, imports SQL, starts containers, or writes to production. If staging fails, the incomplete staging tree is removed.

The staging step is not a complete restore certification. Continue by creating a separate, empty RF983-controlled test deployment with the matching Nextcloud image/version, importing the SQL dump only into that test database, restoring the staged config/data/apps/themes, and running the documented Nextcloud repair and user/file-access checks. Record the tested backup identifier, software versions, start/end timestamps, operator, outcome and measured RTO/RPO. Do not connect the test instance to production storage, production database or public DNS. Do not delete or overwrite the source backup after the rehearsal.


## Read-only host capacity audit

Before production preparation, inspect every existing RF983-controlled storage mount used by the Cloud stack and check available host memory:

```sh
python3 cloud/ops/host_capacity_audit.py \
  --path /var/lib/rf983-cloud \
  --path /var/lib/docker \
  --min-free-bytes 1073741824 \
  --min-available-memory-bytes 1073741824
```

Repeat `--path` for each actual storage directory on the target host; replace the example paths with the real provisioned mount points. The audit is read-only, requires absolute existing directories, rejects symlinked and duplicate paths, reports free bytes and filesystem device IDs, and reads Linux `MemAvailable`. Missing paths or unavailable memory metrics fail closed. Thresholds are operator inputs, not a certified RF983 workload sizing profile. A passing result is only a point-in-time capacity observation: it does not benchmark disk/network throughput, establish redundancy, verify a separate backup device, or prove the host can sustain the radio's listener target. Run it on the actual host; repository CI cannot establish host capacity.
