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

## Part 24 — live RF983 Cloud telemetry readiness gate

The optional `--audit-cloud-runtime` gate connects the existing host snapshot
and network-egress sampler to the unified readiness report. Before running it,
refresh the host snapshot and ensure the installed `rf983-egress.timer` has
produced a recent sample:

```sh
sudo -u rf983 python3 /opt/rf983/Broadcast-Engine/ops/cloud_host_snapshot.py \
  --output /var/lib/rf983/cloud-host-snapshot.json
sudo python3 /opt/rf983/Broadcast-Engine/ops/readiness_report.py \
  --audit-cloud-runtime --require-running --json
```

The gate reads `RF983_NETWORK_INTERFACE` from the protected environment file
unless `--cloud-network-interface` is supplied. It requires both telemetry
files to be regular non-symlink JSON files; checks their schema and freshness
(default maximum age: 30 minutes); requires memory usage below 90% and disk
usage below 85%; requires Nginx, Icecast, RF983 control, playout, monitor and
watchdog services to report active; and confirms the egress sampler is
configured for the same interface. Tune age and usage thresholds with
`--cloud-snapshot-max-age-seconds`, `--cloud-egress-max-age-seconds`,
`--cloud-max-memory-percent` and `--cloud-max-disk-percent`.

This is a fail-closed local telemetry gate, not an external monitoring service.
The host snapshot must be refreshed by the operator before the command; this
change does not install a new timer or alter host services. A passing result
does not prove public reachability, decoded audio, listener capacity, billing
usage, disaster recovery or 24/7 uptime. The report schema is now version 6.

## Full media-catalogue integrity gate

Add `--audit-catalogue` to the readiness command when a populated media library is available:

~~~sh
sudo -u rf983 sh -c 'set -a; . /etc/rf983/rf983.env; set +a; python3 /opt/rf983/Broadcast-Engine/ops/readiness_report.py --audit-catalogue --json'
~~~

The gate reads `RF983_AUTOMATION_DB` and `RF983_MEDIA_ROOT` from the merged environment (defaults: `/var/lib/rf983/automation.sqlite3` and `/var/lib/rf983/media`). It fully probes/decodes the audio inventory and reconciles track/news references, unsafe or missing paths, duplicate hashes, orphan files, duration mismatches and empty playlists. Any catalogue error or inability to complete the audit blocks readiness; warnings remain visible without automatically blocking it.

Control work with `--catalogue-timeout` (1–180 seconds per file; default 30) and `--catalogue-max-files` (1–100000; default 10000). The audit is opt-in because it can take time on a large library. It is read-only: it never edits the database, moves/deletes media or changes playout. Language labels remain operator metadata, not automatic speech recognition; the gate does not verify music/news rights or editorial suitability.


## Unified RF983 Cloud egress readiness

The optional `--audit-cloud-egress` gate combines the local network-egress
sampler with the listener-capacity estimate. Run it with the actual outbound
interface and an operator-measured sustained usable uplink:

~~~sh
sudo python3 /opt/rf983/Broadcast-Engine/ops/readiness_report.py \\
  --audit-cloud-egress --cloud-egress-interface eth0 \\
  --cloud-egress-usable-uplink-kbps MEASURED_KBPS --json
~~~

The gate reads the existing private egress state and the current Linux
`/sys/class/net/INTERFACE/statistics/tx_bytes` counter. It requires a valid
two-sample interval; the first sample is only a baseline, so run the sampler
again after a fresh interval. The default maximum interval is 15 minutes and
can be changed with `--cloud-egress-max-sample-interval-seconds`. A counter
reset, stale interval, missing evidence, invalid interface or capacity
shortfall blocks readiness. The measured interface includes all host traffic,
not only RF983 audio, and the uplink value must come from an operator
measurement.

This is read-only local evidence. It does not prove concurrent-listener
capacity, provider billing/quota status, public audio decode or uptime.
