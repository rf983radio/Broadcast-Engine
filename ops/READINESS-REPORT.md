# Unified RF983 deployment and Cloud operations readiness report

The readiness report combines the existing pre-activation checks (protected
environment file, control deployment prerequisites, host prerequisites,
Icecast configuration and static systemd unit audit) into one redacted result.
Use `--require-running` after activation to add live systemd service/timer
state and effective systemd security checks.

## Optional Cloud operations gates

Storage and backup checks are selectable because a newly provisioned host may
not yet have a media archive. Add:

~~~sh
sudo python3 /opt/rf983/Broadcast-Engine/ops/readiness_report.py --audit-storage --audit-backups --json
~~~

`--audit-storage` invokes the existing read-only storage layout audit for
application data, media, SQLite parent, and local backup directories. The
default minimum free capacity is 1 GiB per checked path; tune it with
`--storage-min-free-bytes`.

`--audit-backups` inventories local media TAR archives and verifies their
manifests and SHA-256 checksums. Defaults require at least one valid archive
not older than seven days and report a target of four retained archives.
Tune these using `--backup-directory`, `--backup-minimum-archives`,
`--backup-maximum-age-days`, and `--backup-target-retention`.

Retention shortfall is a warning, not a failed readiness check, unless the
minimum valid archive or freshness policy is also unmet. No archive is created,
rotated, deleted, uploaded or restored by this report. Storage and backup
checks are opt-in and do not run unless requested.

## Combined operation

For a post-activation local check with all available local gates:

~~~sh
sudo python3 /opt/rf983/Broadcast-Engine/ops/readiness_report.py \
  --require-running --audit-storage --audit-backups --json
~~~

The report remains read-only. It does not change services, configure DNS/TLS
or firewall, test public listener audio, or prove off-host disaster recovery
or 24/7 uptime. A READY result only covers the checks actually selected and
executed at that time.
