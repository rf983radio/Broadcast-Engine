# RF983 RADIO — Backup and recovery

The backup bundle covers both persistent stores used by the current control/automation implementation:
- `state.json`: legacy control API state and now-playing/operator records.
- `automation.sqlite3`: track catalogue, playlists, programmes, Malayalam news and play history.

## Create a backup

Stop is not required for creation: SQLite's online backup API snapshots the database consistently while the application is running. The JSON state is read as a single file; its writer uses an atomic replace. Configure paths explicitly:

```sh
python3 ops/backup_bundle.py \
  --state /var/lib/rf983/state.json \
  --database /var/lib/rf983/automation.sqlite3 \
  --destination /var/backups/rf983 --keep 14
```

Bundles contain a manifest with SHA-256 digests and byte sizes. The closed temporary archive is read back before publication: the creator checks the exact member set, rejects directory/encrypted members, validates ZIP CRCs, compares the embedded manifest, and streams both payloads to re-check their sizes and SHA-256 digests. It flushes the archive, then atomically publishes it with a same-filesystem hard link that refuses to replace an existing timestamped backup, removes the staging name, and syncs the destination directory on POSIX; bundle permissions are 0600. A failed verification or name collision leaves any existing backup untouched. Retention applies only to files named `rf983-backup-*.zip` in the destination directory.

## Verify and restore

**Stop the RF983 services that use the state and database before restoring.** Restore verifies the exact archive member set, JSON structure, SHA-256 digests and SQLite `quick_check` before touching target files. It streams ZIP members to temporary files in 1 MiB chunks rather than loading a member into memory, caps the manifest at 1 MiB, state JSON at 64 MiB and the SQLite database at 2 GiB, rejects encrypted/directory/special-file members, and creates extraction outputs exclusively so pre-existing paths or symlinks are never overwritten. The archive itself is opened through a no-follow, non-blocking file descriptor where supported and must be a regular file; symlink and FIFO archive inputs fail closed rather than being followed or allowed to stall the operator.

```sh
sudo systemctl stop rf983-control.service rf983-playout.service
python3 ops/restore_bundle.py /var/backups/rf983/rf983-backup-YYYYMMDDTHHMMSSffffffZ.zip \
  --state /var/lib/rf983/state.json \
  --database /var/lib/rf983/automation.sqlite3
sudo systemctl start rf983-control.service rf983-playout.service
python3 ops/control_api_check.py
```

The restore stages both incoming files on their destination filesystems, preserves private rollback copies of existing targets, and then replaces the database and state files. If an ordinary replacement or directory-sync operation fails, it attempts to restore every already-replaced target; a target that did not previously exist is removed during rollback. Unsafe symlink and special-file targets are rejected. If rollback itself cannot complete, the command reports and retains the recovery-copy paths instead of deleting the remaining recovery material.

This is rollback-safe for handled process-level failures, **not a crash-atomic transaction across two files**: sudden power loss or kernel failure between the two renames can still leave a mixed pair. Keep all services stopped throughout restore, maintain a known-good backup, and verify service/data health before returning to broadcast. For disaster recovery, preserve a separately verified copy on RF983-controlled offline or independently administered storage. A same-host backup does not protect against host or disk loss; no third-party hosted backup account is required or assumed.

## Scope and limitations

- This is a local backup/restore utility, not off-site replication or a managed backup service.
- SHA-256 detects accidental corruption/tampering only when the manifest and archive are stored securely; it is not a digital signature.
- Media files are not part of this ZIP bundle. Use `ops/media_backup.py` and the weekly `rf983-media-backup.timer` for a separate SHA-256-verified media archive; restore it into a new directory and preserve the relative paths referenced by SQLite.
- The tools do not back up secrets or environment files. Keep the populated environment file root-owned with restrictive permissions and retain an encrypted recovery copy on RF983-controlled offline storage; no hosted secret-manager account is required.
- Restore requires the engine to be stopped to avoid replacing a database that is open by the service.
- Passing backup tests does not prove cloud deployment, audio continuity, or 24/7 broadcast readiness.



## Combined state, database and media recovery rehearsal

The state/database ZIP and media TAR are separate backup artifacts. To rehearse both together without touching production paths, supply both to the isolated recovery drill:

```sh
python3 ops/backup_recovery_drill.py \
  /var/backups/rf983/rf983-backup-YYYYMMDDTHHMMSSffffffZ.zip \
  --media-bundle /var/backups/rf983/media/rf983-media-YYYYMMDDTHHMMSSffffffZ.tar
python3 ops/backup_recovery_drill.py \
  /var/backups/rf983/rf983-backup-YYYYMMDDTHHMMSSffffffZ.zip \
  --media-bundle /var/backups/rf983/media/rf983-media-YYYYMMDDTHHMMSSffffffZ.tar \
  --json \
  --output /var/backups/rf983/evidence/recovery-drill-20261226.json
```

`--output` writes a private (0600), newline-terminated JSON evidence report using a temporary file and atomic no-overwrite publication. The destination must not already exist, so a previous rehearsal report cannot be silently replaced. The report includes the source archive basenames, byte sizes and SHA-256 digests, plus a check that each source artifact remained byte-identical throughout the drill. Missing, symbolic-link and special-file inputs are rejected before the corresponding restore is opened. It does not expose full filesystem paths. Preserve the report with the corresponding backup artifacts. SHA-256 identity is an integrity identifier, not a digital signature or proof of who created the backup.

With `--media-bundle`, the drill verifies the media TAR manifest and every archived SHA-256 digest, restores the media tree into a fresh temporary directory, then hashes every restored file and checks the file-count and byte totals again. The state JSON and SQLite database are restored and checked in that same isolated rehearsal. The JSON report uses schema version 2 and scope `isolated_state_database_media_restore`; without the option, the original state/database-only schema and behavior remain unchanged.

The drill does not alter the source archives, source media, production state/database, service configuration or running services. Temporary restored content is removed when the drill exits. A successful result demonstrates that these backup artifacts can be verified and restored together on the machine running the drill; it does **not** prove the host can be rebuilt, secrets/configuration can be recovered, backups survive loss of that machine, or a live stream will resume. Keep at least one separately verified copy on RF983-controlled storage outside the production host.

## Isolated recovery rehearsal

Run the rehearsal against a recent state/database bundle before a planned release or recovery exercise:

```sh
python3 ops/backup_recovery_drill.py /var/backups/rf983/rf983-backup-YYYYMMDDTHHMMSSffffffZ.zip
python3 ops/backup_recovery_drill.py /var/backups/rf983/rf983-backup-YYYYMMDDTHHMMSSffffffZ.zip --json
```

The drill calls the existing archive verifier and restores both files only beneath a newly created temporary directory. It checks that the JSON state is an object, SQLite passes `PRAGMA quick_check`, and restored files have owner-only permissions on POSIX systems. Temporary files are removed automatically. It does not write to production paths, stop services, copy media, inspect secrets or contact external services.

This rehearsal covers only the JSON/SQLite backup bundle. It does not validate the separate media archive, environment/configuration recovery, a full host rebuild, off-host availability or live broadcast continuity. Test media restore separately using the self-hosted media-backup workflow, and retain protected recovery copies under RF983 control.

## Rollback integrity rehearsal

The isolated state/database drill also performs a controlled failure-injection
rehearsal against temporary copies. It deliberately makes the second file
replacement fail after the first has been installed, then verifies that the
first target is restored byte-for-byte, both original targets remain unchanged,
and staging and rollback temporary files are cleaned up. The injected failure
and all targets remain inside the drill's private temporary directory. This
check runs whether or not the optional media bundle is supplied.

This validates the restore utility's handled process-level rollback path. It
does not simulate sudden power loss, kernel failure, storage-controller
failure, or a crash between renames; the two-file restore is not a
crash-atomic transaction. When `--media-bundle` is used, the existing combined
state/database/media verification remains enabled alongside this rollback
check.
