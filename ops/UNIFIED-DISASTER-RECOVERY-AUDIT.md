# RF983 unified disaster-recovery audit

Run the read-only audit on the RF983 host:

    python3 ops/unified_disaster_recovery_audit.py --json

The audit fully verifies every recognized state ZIP bundle (state JSON, SQLite snapshot and SHA-256 manifest) and every recognized media TAR bundle (member inventory, sizes and SHA-256 checksums). It evaluates freshness, minimum archive count and target retention separately for both backup classes.

## Default policy

| Policy | Engine state | Media library |
|---|---:|---:|
| Maximum age | 36 hours | 192 hours |
| Minimum valid archives | 1 | 1 |
| Target retention | 14 | 4 |

A missing, corrupt, unsafe, materially future-dated or stale recovery set produces NO_GO. A retention shortfall is reported as a warning; it does not by itself invalidate a fresh, verified recovery point.

## Filesystem separation

The audit can compare source and backup device IDs:

    python3 ops/unified_disaster_recovery_audit.py --require-separate-filesystems --json

Without the strict flag, same-filesystem placement is a warning. With it, same-device placement is a NO_GO. Different filesystems on one physical host are not off-host disaster recovery; host, controller, power or site loss can still affect both.

## Configuration

Override directories and policy thresholds with the CLI options shown by --help. The audit is read-only: it does not create, delete, rotate, copy or restore archives. It fully hashes all recognized media backups, so runtime grows with the total media archive size.

## Scope and limitations

This report proves local archive integrity against each archive's own manifest and checks local retention/freshness policy. It does not authenticate who created an archive, prove that backups are stored off-host, test remote recovery, guarantee a successful production restore, or establish that the live service remains healthy. The full operational acceptance sequence separately performs isolated restore drills for the newest state and media archives.
