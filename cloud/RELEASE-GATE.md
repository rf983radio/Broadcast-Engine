# RF983 CLOUD release gate — 26 December 2026

This checklist is intentionally fail-closed. A green local diagnostic is not proof of a secure or production-ready cloud.

## Required before public launch

- [ ] RF983-controlled, always-on Linux host is available and reboot-tested.
- [ ] Persistent storage is mounted, capacity-tested and owned/controlled by RF983.
- [ ] Public hostname, DNS and trusted HTTPS certificate work externally.
- [ ] Reverse proxy is configured with explicit trusted proxy addresses; admin endpoints are not exposed.
- [ ] `cloud/ops/preflight.py` passes on the deployment host.
- [ ] `cloud/ops/preflight.py --production` passes with every Compose service pinned to an operator-reviewed immutable SHA-256 image digest.
- [ ] All four Compose services (database, Redis, Nextcloud, cron) are running and healthy.
- [ ] `cloud/ops/preflight.py` passes, including the immutable image audit; all four resolved service images use reviewed immutable SHA-256 digests and Nextcloud web/cron share one exact image reference.
- [ ] Nextcloud setup is complete; unique admin credentials are held offline by the operator.
- [ ] Upload, download, rename, delete, sharing and account-permission tests pass with non-sensitive test files.
- [ ] External HTTPS and certificate checks pass from outside the host network.
- [ ] Backup is stored on a separate protected filesystem and checksum verification passes.
- [ ] Backup verification passes, including archive path/type/size safety checks.
- [ ] Restore staging completes into a new private directory without production writes.
- [ ] A full application restore rehearsal succeeds on an isolated instance with the matching Nextcloud version; backup creation and staging alone are insufficient.
- [ ] Measured RTO/RPO, tested backup identifier and restore evidence are recorded.
- [ ] Firewall, SSH, updates, monitoring, disk alerts and incident contacts are configured.
- [ ] Privacy notice, retention policy, account recovery and operator procedures are approved.

## Run diagnostics

From the repository root on the host:

```sh
python3 cloud/ops/compose_image_pin_audit.py --env-file cloud/.env
python3 cloud/ops/preflight.py
python3 cloud/ops/preflight.py --production
python3 cloud/ops/release_readiness.py \
  --local-url http://127.0.0.1:8088/status.php \
  --public-url https://cloud.YOUR-REAL-DOMAIN \
  --backup-dir /absolute/path/to/latest/backup \\
  --restore-evidence /absolute/path/to/private/restore-evidence.json
```

The diagnostic checks Docker Compose service states, local Nextcloud HTTP, public HTTPS, certificate trust/expiry, backup manifest checksums and a fresh isolated application-restore evidence report. The separate production preflight additionally blocks mutable image tags until the operator supplies reviewed digest-pinned image references. It does not test authentication, WebDAV workflows, storage performance, firewall policy or backup encryption.

## Launch decision

Do not announce public availability while any required item above is unchecked. If the host, domain, TLS, storage or restore rehearsal is unavailable by the deadline, ship a clearly labelled private preview or delay the public cloud launch. Do not substitute GitHub Actions, a developer PC or a free-tier third-party host for RF983-owned production infrastructure.


## Restore rehearsal commands

```sh
bash cloud/ops/verify-backup.sh /absolute/path/to/latest/backup
python3 cloud/ops/restore_rehearsal.py \
  /absolute/path/to/latest/backup \
  /absolute/path/to/new/private/staging-directory
```

The second command only stages verified files. It does not import SQL or prove that Nextcloud can start. Complete the isolated application restore and user/file-access tests before marking the restore gate complete.


## Required isolated restore evidence

The release diagnostic now returns `BLOCKED` unless `--restore-evidence` and
`--backup-dir` are both supplied. The evidence file must be private (owner-only,
single-link regular file), no larger than 64 KiB, timezone-aware and no older
than 26 hours. Its `backup_manifest_sha256` must match the exact `SHA256SUMS`
file in the verified backup directory. Unknown/duplicate JSON keys, missing
checks, false checks, stale timestamps and boolean schema versions are rejected.

After importing the staged database and files into a separate test instance,
create a private JSON report with exactly this shape (all checks must be the
boolean `true`):

```json
{
  "schema_version": 1,
  "generated_at": "2026-12-23T18:00:00+05:30",
  "test_instance": "isolated-nextcloud-restore-test",
  "backup_manifest_sha256": "<64-character lowercase SHA-256 of backup/SHA256SUMS>",
  "checks": {
    "isolated_instance": true,
    "database_import": true,
    "nextcloud_start": true,
    "health_check": true,
    "file_read": true,
    "file_write": true,
    "user_access": true,
    "version_match": true,
    "production_untouched": true
  }
}
```

This is an operator attestation, not cryptographic proof that the restore steps
occurred. Keep supporting logs and measurements privately; do not fabricate the
report. The verifier binds it to the exact backup and enforces freshness/schema,
but a human operator must still witness the isolated restore and approve RTO/RPO.


The image pin audit must pass before `docker compose up -d` or systemd activation. Mutable tags such as `latest`, `apache`, `11.4` or `7.4-alpine` without a digest are not acceptable for production because a later pull could silently change the deployed bits. Use an explicit reviewed tag plus its immutable registry digest.
