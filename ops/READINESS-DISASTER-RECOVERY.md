# Unified disaster-recovery readiness integration

`ops/readiness_report.py` can include the existing unified disaster-recovery audit with `--audit-disaster-recovery`. This brings state and media backup verification into the same redacted readiness result as host, systemd, Icecast, storage and other optional checks.

The integration is opt-in to preserve the existing default runtime cost and read-only behavior. It forwards state/media backup paths, freshness windows, minimum archive counts, retention targets, source directories and the optional separate-filesystem requirement to the audited verifier. Any failed recovery check blocks overall readiness; retention shortfalls remain warnings according to the underlying audit policy.

Example:

```sh
python3 ops/readiness_report.py --audit-disaster-recovery --json
```

Defaults:
- State archives: `/var/backups/rf983/state`
- Media archives: `/var/backups/rf983/media`
- State freshness: 36 hours
- Media freshness: 192 hours
- Minimum verified archives: one in each archive class
- Retention targets: 14 state and 4 media archives

Use `--require-separate-backup-filesystems` when policy requires backup directories to reside on a different filesystem from their source data. Without it, same-filesystem placement is a warning because a device failure could affect both copies.

The integration never creates, rotates, deletes or restores backups. A GO result proves only the configured local archive checks at the time of audit; it does not establish off-host recovery or prove that a restore will succeed.
