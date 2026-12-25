# RF983 local backup freshness intelligence

The authenticated Operator Studio endpoint `GET /api/v2/backups/status` provides a read-only inventory of the newest local engine-state and media-library backup files.

## What it checks

- Engine state backups matching `rf983-backup-YYYYMMDDTHHMMSSffffffZ.zip` in `RF983_BACKUP_DIR` (default: `/var/backups/rf983`).
- Media archives matching `rf983-media-YYYYMMDDTHHMMSSffffffZ.tar` in `RF983_MEDIA_BACKUP_DIR` (default: `/var/backups/rf983/media`).
- The newest regular, non-symlink file in each directory, its modification time, age and byte size.
- Missing, stale, invalid, and inaccessible locations fail closed as attention states.

Freshness thresholds are configurable with `RF983_STATE_BACKUP_MAX_AGE_HOURS` (default 36 hours) and `RF983_MEDIA_BACKUP_MAX_AGE_HOURS` (default 192 hours). Values must be between 0.1 and 720 hours. The API does not return absolute paths or backup contents.

## What it does not prove

The endpoint intentionally does not open or checksum large media archives during the Operator Studio's 10-second refresh cycle. It reports `integrity: not_checked`. File presence and age do not prove archive integrity, a successful restore, off-host replication, or disaster recovery.

Use the explicit commands for content verification and an isolated restore rehearsal:

```bash
python3 ops/media_backup.py verify /var/backups/rf983/media/<archive>.tar
python3 ops/media_backup_recovery_drill.py /var/backups/rf983/media/<archive>.tar --json
```

State and media backups remain local to the configured host unless a separately designed and approved off-host process is deployed. This feature does not configure external services or move data off the RF983 host.
