# RF983 independent recovery replica audit

The local backup timers protect against routine file loss, but a backup on the
same host is not sufficient for host or disk failure. RF983 can use a
project-controlled mounted recovery target (for example, a separately
administered RF983 storage host or an offline disk mounted during replication).

Configure `RF983_RECOVERY_REPLICA_ROOT` in the protected environment with the
mountpoint root. Replicate the newest state ZIP and media TAR archives into
that directory while preserving their exact filenames. Keep replica files
owner-only (mode `0600` on POSIX). The audit is read-only and never mounts,
copies, deletes, rotates, or repairs backups.

Run:

```sh
sudo -u rf983 sh -c '. /etc/rf983/rf983.env; python3 /opt/rf983/Broadcast-Engine/ops/recovery_replica_audit.py --json'
```

Optional freshness override:

```sh
python3 ops/recovery_replica_audit.py --replica-root /mnt/rf983-recovery --max-age-hours 72 --json
```

The gate requires:
- Each source ZIP/TAR to pass its internal manifest, member inventory, size and SHA-256 integrity verifier before a matching replica can be accepted.
- Source identity, size and timestamps are checked around verification so replacement or mutation during the audit fails closed.
- Freshness to be measured from the verified archive manifest timestamp (timezone-aware), not merely a filesystem modification time.
- Private owner-only source archives and a private owner-only replica directory.
- A real mountpoint with no symlink components.
- A device ID different from both local state and media backup source devices.
- The latest expected state and media archives to exist on both sides.
- Source archives to be no older than the configured window (default 168 hours)
  and not more than 60 seconds in the future.
- Exact size and SHA-256 equality for each source/replica pair.
- Owner-only permissions on source archives, replica files and the replica root directory.

A missing, stale, internally corrupt, tampered, symlinked, broadly permissioned, or same-device
replica produces NO_GO. Exit code 0 means all checks passed, 1 means an audit
check failed, and 2 means the audit could not safely run or no replica root was
configured.

## Important boundary

A distinct mount/device is only a local topology signal. It does **not** prove
that the storage is physically off-host, independently administered, encrypted,
immutable, or recoverable after loss of the machine hosting that mount. The
operator must verify those properties for the chosen RF983-controlled
infrastructure. No third-party hosted backup service is required or assumed.
