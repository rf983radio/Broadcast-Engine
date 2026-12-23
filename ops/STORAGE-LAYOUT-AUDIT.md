# RF983 Cloud — persistent storage layout audit

Run the read-only storage audit on the RF983-controlled Linux host:

```sh
python3 ops/storage_layout_audit.py
python3 ops/storage_layout_audit.py --json
python3 ops/storage_layout_audit.py --require-separated-backups --json
```

Defaults follow the existing RF983 layout: application data and SQLite
under `/var/lib/rf983`, media under `/var/lib/rf983/media`, and local
archives under `/var/backups/rf983`. Override paths with `--data`,
`--media`, `--database`, `--backups`, or `--media-backups`.
The default minimum available capacity is 1 GiB per checked directory;
override it with `--min-free-bytes` (zero disables the threshold).

The audit checks required directories for availability, directory type,
symbolic-link components and available capacity. It reports path, mode,
UID/GID, filesystem device ID and capacity metadata. The SQLite database may
not exist yet, but its parent must be present; if it exists, it must be a
regular, non-symlink file. No database contents are read.

By default, when source and backup paths share a filesystem, the report emits a warning for diagnostics. **Before production activation, the strict command `--require-separated-backups` is mandatory:** it returns a failed readiness result if either state or media backups share the source filesystem. Both backup destinations must be mounted on distinct filesystems from their corresponding source. A separate directory or Docker volume on the same filesystem does not qualify. This still does not prove the backup is physically off-host, encrypted, or restorable. This check does not create directories, change ownership
or permissions, write test files, verify archive checksums, or prove off-host
disaster recovery. It is a local storage-layout and capacity gate, not a
backup-restore certification.

The utility uses only the Python standard library and supports Python 3.10+.
