# RF983 Cloud — media backup policy audit

Run the read-only backup inventory audit:

~~~sh
python3 ops/backup_policy_audit.py
python3 ops/backup_policy_audit.py --json
~~~

The default archive directory is `/var/backups/rf983/media`. The policy
defaults require at least one valid archive, an archive no older than seven
days, and a target retention inventory of four valid archives. Override the
directory with the positional argument and adjust policy with
`--minimum-archives`, `--maximum-age-days`, and `--target-retention`.

Each matching RF983 media TAR archive is opened and fully verified using the
existing media-backup manifest and SHA-256 verifier. Symlink archives,
unreadable archives and invalid bundles fail integrity. The report includes
archive names, sizes, manifest timestamps and verified file/byte totals.
Archive age is derived from the manifest creation timestamp, not filesystem
mtime. A small 30-second timestamp skew is tolerated because archive creation
and the audit clock are sampled independently; manifests more than 30 seconds
in the future do not satisfy freshness.

The retention target is a warning rather than a destructive cleanup request.
This utility never rotates or deletes archives, creates backups, uploads data,
or restores into production. It does not prove off-host resilience; combine
it with the isolated restore drill and a separately controlled off-host copy
when such infrastructure is available.

The tool uses existing RF983 backup verification code and Python standard
library only. It supports Python 3.10+.
