# RF983 CLOUD release gate — 26 December 2026

This checklist is intentionally fail-closed. A green local diagnostic is not proof of a secure or production-ready cloud.

## Required before public launch

- [ ] RF983-controlled, always-on Linux host is available and reboot-tested.
- [ ] Persistent storage is mounted, capacity-tested and owned/controlled by RF983.
- [ ] Public hostname, DNS and trusted HTTPS certificate work externally.
- [ ] Reverse proxy is configured with explicit trusted proxy addresses; admin endpoints are not exposed.
- [ ] `cloud/ops/preflight.py` passes on the deployment host.
- [ ] All four Compose services (database, Redis, Nextcloud, cron) are running and healthy.
- [ ] Nextcloud setup is complete; unique admin credentials are held offline by the operator.
- [ ] Upload, download, rename, delete, sharing and account-permission tests pass with non-sensitive test files.
- [ ] External HTTPS and certificate checks pass from outside the host network.
- [ ] Backup is stored on a separate protected filesystem and checksum verification passes.
- [ ] Backup verification passes, including archive path/type/size safety checks.\n- [ ] Restore staging completes into a new private directory without production writes.\n- [ ] A full application restore rehearsal succeeds on an isolated instance with the matching Nextcloud version; backup creation and staging alone are insufficient.\n- [ ] Measured RTO/RPO, tested backup identifier and restore evidence are recorded.
- [ ] Firewall, SSH, updates, monitoring, disk alerts and incident contacts are configured.
- [ ] Privacy notice, retention policy, account recovery and operator procedures are approved.

## Run diagnostics

From the repository root on the host:

```sh
python3 cloud/ops/preflight.py
python3 cloud/ops/release_readiness.py \
  --local-url http://127.0.0.1:8088/status.php \
  --public-url https://cloud.YOUR-REAL-DOMAIN \
  --backup-dir /absolute/path/to/latest/backup
```

The diagnostic checks Docker Compose service states, local Nextcloud HTTP, public HTTPS, certificate trust/expiry and backup manifest checksums. It does not test authentication, WebDAV workflows, storage performance, firewall policy, backup encryption or restoreability.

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
