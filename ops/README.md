## Part 5 evidence provenance release gate

Before the Part 5 launch-readiness report, run `python3 ops/content_evidence_preflight.py --database /var/lib/rf983/automation.sqlite3 --evidence-root /var/lib/rf983/content-evidence --source-permissions-manifest source-permissions.json`. It verifies the actual bytes for every recorded rights/news evidence reference and requires a current, hash-bound human permission record for every enabled news source. The combined `part5_launch_readiness.py` and `daily_operations_report.py` now require this gate; the evidence directory and manifest remain private host data and must never be committed to Git. See [Part 5 evidence provenance](../docs/part5-evidence-provenance.md).

## Playout decision provenance

The local runtime status records why the current item was selected,
including when the continuity playlist is in use. Operator Studio shows this
reason without exposing it on the public listener API. See
[Playout decision provenance](PLAYOUT-DECISION-PROVENANCE.md).

## RF983 Cloud media backup policy audit

Run `python3 ops/backup_policy_audit.py --json` to inventory local media
archives, fully verify each manifest and SHA-256 digest, and check freshness
and retention targets. The audit is read-only and never rotates or deletes
archives. See [Media backup policy audit](BACKUP-POLICY-AUDIT.md).

## RF983 Cloud persistent storage audit

Run `python3 ops/storage_layout_audit.py --json` before provisioning media
or relying on local backups. The read-only audit checks data, media, SQLite
parent and backup directories for availability, symlink components and free
capacity. It reports ownership and permission metadata, and warns when source
and backup directories share a filesystem. Use `--require-separated-backups` for production acceptance; it fails if either backup pair shares a filesystem. The database may be absent before
first startup, but its parent must exist. See
[Persistent storage layout audit](STORAGE-LAYOUT-AUDIT.md). This does not
write test files, verify archive contents or establish off-host recovery.

# Host bootstrap

See [Host bootstrap](HOST-BOOTSTRAP.md) and run `sudo python3 ops/host_bootstrap.py --plan` to preview the Debian/Ubuntu host preparation. `--all` installs Python, FFmpeg, Icecast and Nginx from configured APT sources, creates the dedicated service account and persistent directories, copies the example environment only when absent, installs the existing systemd units and reloads systemd. The temporary APT service-start policy is a valid executable shell script and is removed after package installation. It does not start services, change firewall rules, overwrite Icecast configuration, or certify public audio.

The generated environment file is root-owned and group-readable by the dedicated `rf983` service group (`root:rf983`, mode `0640`). Keep those permissions so the documented service-account preflight commands can read it without exposing it to other local users.

# RF983 Radio operational checks

Operator API security controls and deployment caveats are documented in [Operator API protection](../docs/operator-api-protection.md).

## Final production release gate

See [Production release gate](PRODUCTION-RELEASE-GATE.md). A GO decision requires fresh independent FFmpeg audio-decode and continuous-silence evidence from the actual public listener in addition to host, monitor, stream-soak, concurrent-listener and full media-library checks.

## Part 9 — schedule-accurate playout

The continuous playout loop checks the active schedule once per second while decoding
media. When a Malayalam news item becomes due, it stops the current decoder and
starts the bulletin on the next scheduling iteration. The persistent FFmpeg/Icecast
encoder remains connected, so this transition does not intentionally create a new
listener stream session.

Programme playlist changes continue to take effect at media-item boundaries. An
already-playing news item is not restarted by its own due entry. A newly due,
different news item can preempt the current item according to the scheduler's
news-first priority.

The one-second schedule poll plus the bounded PCM read/write chunk means the
transition is near-real-time, not hard real-time. Validate actual timing and audio
continuity on the target host before relying on it for a live bulletin.

## Point-in-time stream check

`stream_healthcheck.py` performs a lightweight HTTP check against the
configured audio stream endpoint. It verifies a successful response and
received bytes; it does not decode audio or prove continuous operation.

```sh
export STREAM_URL="https://your-real-listener-url"
python3 ops/stream_healthcheck.py
```

Optional timeout: `STREAM_CHECK_TIMEOUT` (default 10 seconds).

## Public audio decode probe

Use the independent FFmpeg probe to verify that a real listener endpoint
contains decodable audio for a bounded sample window:

```sh
STREAM_URL="https://your-real-listener-url" \
  python3 ops/audio_stream_probe.py --duration 30 --timeout 50 \
  --report /tmp/rf983-audio-probe.json
```

The probe requires FFmpeg, one HTTP(S) listener connection and a decoded
timeline reaching at least 90% of the requested duration. It also detects
continuous silence at -50 dB with a 0.5-second window; more than three seconds
of continuous silence fails by default, including trailing silence at sample
end. Set `RF983_WATCHDOG_MAX_SILENCE_SECONDS` or pass
`--max-silence-seconds` to change the limit. It does not record the URL in its report. See [Audio stream validation](AUDIO_STREAM_VALIDATION.md).

## Continuous stream soak check

After a real public listener URL exists, use one long-lived connection:

```sh
STREAM_URL="https://your-real-listener-url" python3 ops/stream_soak_test.py --duration 3600 --timeout 15 --report /tmp/rf983-soak.json
```

The report includes elapsed time, bytes received, average transfer rate and
connection count. It does not decode audio or test concurrent listeners.

## Continuous public audio watchdog

`stream_watchdog.py` repeatedly connects as a listener and asks FFmpeg to
decode a short sample. It uses consecutive-failure and recovery thresholds,
writes a private atomic status snapshot, records state transitions to JSONL,
and records transitions only in RF983-controlled local files.

```sh
STREAM_URL="https://your-real-listener-url" \
python3 ops/stream_watchdog.py --interval 30 --sample-duration 8 --timeout 20 \
  --status /var/lib/rf983/watchdog-status.json \
  --events /var/log/rf983/watchdog-events.jsonl
```

The watchdog is local-only and makes no external notification calls. Review [Continuous stream watchdog](STREAM_WATCHDOG.md) and the sample [systemd unit](rf983-watchdog.service) before deployment.
The watchdog now also runs FFmpeg's `silencedetect` filter at -50 dB and
fails a sample when one continuous silence interval exceeds 3 seconds by
default. Override the limit with `--max-silence-seconds` or set
`RF983_WATCHDOG_MAX_SILENCE_SECONDS` in the protected environment file.
This catches a
decodable but silent feed; it does not assess loudness balance, clipping,
programme content or music licensing. The watchdog does not automatically
restart the publisher because a public listener failure may be caused by a
network or streaming-server issue.

## Combined state, database and media recovery rehearsal

After creating both a state/database ZIP and a separate media TAR, rehearse them
together without touching live data:

```sh
python3 ops/backup_recovery_drill.py /var/backups/rf983/rf983-backup-FILE.zip \
  --media-bundle /var/backups/rf983/media/rf983-media-FILE.tar --json
```

The drill verifies both manifests, restores state, SQLite and media into a
temporary workspace, then re-hashes the restored media files and checks file
and byte totals. It removes the temporary restore on exit. It does not restore
host configuration/secrets, test off-host copies or certify live broadcast
recovery. See [Backup and recovery](BACKUP_RECOVERY.md).

## Host clock synchronization

Before the full operational acceptance run, inspect the host clock with
`python3 ops/host_clock_sync_audit.py --max-offset-seconds 0.5`. The audit is
read-only, checks systemd's synchronized-clock status or chrony tracking, and
fails closed if neither can verify synchronization. Full operational
acceptance now includes this as a mandatory gate and writes a redacted
`host-clock-sync.json` evidence artifact. See
[Host clock synchronization](HOST-CLOCK-SYNCHRONIZATION.md).

## Host and recovery checks

See [Part 3 Operations Runbook](PART3-OPERATIONS.md) for deployment preflight,
systemd startup, integrity-checked backup, verify-only restore and the daily
backup timer. See [Backup and recovery](BACKUP_RECOVERY.md) for bundle format,
verification and recovery limitations.

Create a backup with `python3 ops/backup_bundle.py`; restore with
`python3 ops/restore_bundle.py <bundle.zip>` after stopping the service.
Run the deployment checks using the documented environment in the runbook.

## Part 10 — media catalogue intelligence

See [Media Catalogue Intelligence](../docs/media-catalogue-intelligence.md) for the read-only catalogue-to-filesystem audit. It checks missing references, full audio decode, byte-identical duplicates, orphan files, track-duration drift, empty playlists and Malayalam news language tags. It never deletes or edits media.

Run after the automation database and media library have been populated:

```sh
python3 ops/catalogue_intelligence.py --database /var/lib/rf983/automation.sqlite3 --media-root /var/lib/rf983/media --json-out /var/tmp/rf983-catalogue-audit.json
```

## Media audit and deployment preflight

See [Media audit and deployment preflight](MEDIA_AND_PREFLIGHT.md) for the
FFmpeg-backed media decode audit and deployment prerequisite checker.

Install FFmpeg and ffprobe, then run:

```sh
python3 ops/media_audit.py /var/lib/rf983/media --timeout 180 --json-out media-audit.json
python3 ops/preflight.py
python3 ops/preflight.py --require-stream
```

The media audit probes each supported file and performs a full FFmpeg decode
pass. It reports codec, sample rate, channels, duration and pass/fail totals.
It does not check copyright, language, loudness or editorial quality.

The preflight checks Python, FFmpeg/ffprobe, data/media directory access,
SQLite integrity, operator-token length, API bind exposure and stream-source
configuration. Source credentials are not printed. The source URL check is
configuration-only; it does not connect to Icecast or prove that a mount can
accept audio. `--require-stream` makes missing/invalid source configuration
a hard failure.

## Part 4 playout supervision

See [Part 4 — Playout supervision](../docs/part-4-playout-supervision.md).
The playout preflight validates the source configuration, FFmpeg MP3 encoder,
default playlist and referenced media files before the dedicated systemd
playout service starts. `host_acceptance.py` combines preflight, active
runtime status, control API health and a public stream response check.

Neither utility proves live playback, continuous service, schedule transitions,
listener capacity or 24/7 uptime. Keep source credentials and operator tokens
in protected environment files; never commit them.

## Part 7 — Independent stream monitor

Install `ops/rf983-monitor.service` to continuously compare the playout heartbeat, local control health and public listener audio signature. The monitor writes a private atomic report and deduplicated local transition history; it does not send external alerts or restart the publisher. See [Part 7 monitor guide](../docs/part-7-independent-monitor.md).

## Self-hosted infrastructure policy and local preflight

RF983 runtime services must run on infrastructure owned or directly controlled by the project. Do not add hosted radio, database, storage, monitoring, authentication, webhook or automation dependencies. See [Self-hosted infrastructure blueprint](../docs/self-hosted-infrastructure.md) and [Linux self-hosted deployment](DEPLOYMENT.md).

Run the local host readiness check after configuring the RF983 environment and local Icecast service:

```sh
python3 ops/self_hosted_preflight.py
python3 ops/self_hosted_preflight.py --json
```

The current preflight checks Python 3.10+, FFmpeg/ffprobe/systemctl/Icecast binaries, the FFmpeg MP3 encoder, loopback-only control bind, operator-token length, a credentialed private/local Icecast source URL, a configured default playlist, persistent data/media/database/backup directory access, and the local Icecast systemd service state. It does not print source credentials or make external network requests.

A passing preflight is only a local prerequisite check. It does not verify public routing, TLS, actual decoded listener audio, schedule transitions, listener capacity, backup restoration or continuous uptime. Complete the production release gate against the real public listener before launch.

## Self-hosted media backup

The host bootstrap installs a weekly `rf983-media-backup.timer` and its
oneshot service. It stores a SHA-256-verified, uncompressed archive on the
RF983-controlled host. Use the CLI to create, verify or restore an archive:

```sh
python3 ops/media_backup.py create --keep 4
python3 ops/media_backup.py verify /var/backups/rf983/media/FILE.tar
python3 ops/media_backup.py restore /var/backups/rf983/media/FILE.tar --destination /var/lib/rf983/media-restored
```

Restore refuses to overwrite an existing directory. Validate the restored
library, then perform a maintenance-window cutover. This is local protection,
not off-host disaster recovery.

## Part 13 — isolated backup recovery rehearsal

Before relying on a state/database backup, run `python3 ops/backup_recovery_drill.py /path/to/rf983-backup.zip`. The drill invokes the existing restore verifier using temporary targets, then checks restored JSON, SQLite integrity and owner-only permissions. Add `--json` for a machine-readable report. It does not replace live files or contact external services. See [Backup and recovery](BACKUP_RECOVERY.md) for its scope and limitations.

## Systemd deployment audit

Run `python3 ops/systemd_audit.py` before enabling RF983 services. The read-only, fail-closed audit checks all ten installed service/timer files for the dedicated service identity, systemd isolation, restart policy, bounded writable paths, the two persistent backup timers and the periodic egress timer. Use `--json` for machine-readable output. See [Systemd deployment audit](SYSTEMD-AUDIT.md). It does not inspect a running host or certify public audio/uptime.


## Unified deployment readiness report

Run `python3 ops/readiness_report.py` after host preparation and before enabling RF983 services. It combines environment-file permission/parsing checks, control environment and filesystem validation, host prerequisite checks and the installed systemd unit audit into one fail-closed report. After activation, add `--require-running` to verify services and backup timers. Add `--audit-storage` and `--audit-backups` to include the persistent-storage and media-backup integrity/freshness gates. Use `--json` for machine-readable output. See [Unified readiness report](READINESS-REPORT.md). Both modes are read-only and neither certifies public audio or uptime. The same report also audits the local Icecast XML for protected permissions, strong distinct source/admin credentials, listener/control-port separation, the public `/rf983.mp3` mount and publisher credential agreement; override its path with `--icecast-config` if needed. This remains local configuration evidence, not proof of public reachability or decoded listener audio.

## Public Nginx/Icecast edge preflight

Before public launch, run `python3 ops/edge_preflight.py --json`. This read-only check validates the effective Nginx configuration and TLS listener, real server name, certificate expiry and private-key permissions, then inspects live sockets to ensure HTTPS is public while Icecast and the control API remain loopback-only. It also checks Nginx and Icecast service state. See [Public edge preflight](EDGE-PREFLIGHT.md). It does not change host configuration or certify DNS, firewall reachability, public audio or uptime.


## Part 16 — effective systemd security audit

The static unit audit cannot detect local systemd drop-in overrides. Run `python3 ops/effective_systemd_audit.py --json` on the RF983 host to inspect effective loaded properties for all six services, including identity, hardening, restart policy and exact writable/read-only path boundaries. The post-activation readiness command (`python3 ops/readiness_report.py --require-running --json`) includes this audit automatically. It is read-only and fails closed; see [Effective systemd security audit](EFFECTIVE-SYSTEMD-AUDIT.md).


## Part 17 — systemd stalled-playout watchdog

The continuous playout service is a systemd `Type=notify` unit with a
30-second watchdog. The runtime reports readiness after its local supervisor initializes,
even while Icecast is temporarily unavailable, and sends progress heartbeats
during publisher retries, active playout, scheduling and idle waits. A blocked local loop is terminated and restarted by systemd;
ordinary publisher failures continue to use the runtime's bounded retry policy.
This does not restart playout for a listener-only watchdog failure and does not
prove that public audio is healthy. After updating the host checkout, run
`sudo systemctl daemon-reload`, restart `rf983-playout.service`, then inspect
its status and journal. The static and effective systemd audits enforce the
notify/watchdog configuration. See [continuous playout](../docs/continuous-playout.md).


## Unified operator incident timeline

The authenticated Operator Studio correlates engine health incidents, independent host-monitor transitions and public audio watchdog state changes into one read-only, newest-first timeline. It uses only the existing local incident database, monitor report and watchdog event log. Missing sources remain visibly unavailable; an empty timeline is not a health certificate. See [Unified operator incident timeline](INCIDENT-TIMELINE.md).


## Full operational acceptance

See [Full operational acceptance](FULL-OPERATIONAL-ACCEPTANCE.md) for the single fail-closed host-clock, host/runtime, broadcast-rights, backup, recovery, audit, incident-source, public-watchdog and public-audio acceptance command. It verifies that the playout unit references the configured private environment file, runtime rights enforcement is enabled, and every enabled catalogue asset has current broadcast permission before public-stream checks run. It writes private local evidence and never changes production services or sends data to third parties.


## Public endpoint configuration audit

Run `python3 ops/public_endpoint_audit.py --json` before publishing the website configuration. It requires an explicit public HTTPS `/stream` URL and a comma-separated HTTPS origin allowlist containing that listener host. It rejects placeholder/local/private endpoints, wildcard origins, embedded credentials, query strings, fragments, paths on origins and nonstandard ports. See [Public endpoint audit](PUBLIC-ENDPOINT-AUDIT.md).

This is a configuration-policy check only. It does not resolve DNS, verify TLS, test HTTP reachability, decode audio, prove uptime, or establish infrastructure ownership. A passing report is not a live-broadcast certification.


## RF983 Cloud host observability foundation

See [RF983 Cloud host resource snapshot](CLOUD-HOST-SNAPSHOT.md). Run `python3 ops/cloud_host_snapshot.py --json` for a read-only point-in-time report of CPU load, memory, the RF983 data filesystem, network byte/packet counters and local systemd service states. Use `--output /var/lib/rf983/cloud-host-snapshot.json` to write an atomically replaced mode-0600 report. This is local diagnostics, not a continuous monitoring daemon or proof of public reachability, decoded audio, capacity or uptime.

## Part 18 — bounded operator-invoked playout recovery

`recovery_controller.py` provides a guarded, local recovery request for `rf983-playout.service`. It defaults to dry-run and only considers systemd states `inactive` or `failed`; it never restarts a service because a public listener probe failed. Explicit `--apply` is required to request a restart. A lock, atomic attempt ledger, three-attempt/15-minute circuit breaker, minimum spacing and bounded exponential cooldown prevent restart loops. Corrupt state and unknown systemd state fail closed. It is not installed as a timer or daemon. See [Bounded recovery controller](BOUNDED-RECOVERY-CONTROLLER.md).

Dry-run:

```sh
sudo /usr/bin/python3 /opt/rf983/Broadcast-Engine/ops/recovery_controller.py
```

Only after reviewing local evidence, an authorised operator can request:

```sh
sudo /usr/bin/python3 /opt/rf983/Broadcast-Engine/ops/recovery_controller.py --apply
```

A successful systemd command is not proof of restored audio. Repeat host acceptance, control API, public decode and independent monitor checks.


## RF983 Cloud stream egress capacity audit

Run `python3 ops/stream_capacity_audit.py --stream-bitrate-kbps 128 --target-listeners 25 --usable-uplink-kbps MEASURED_KBPS --json` to estimate listener capacity after protocol overhead and a reserved bandwidth margin. The usable uplink must be measured; nominal interface speed is not evidence. Integrate this optional gate into `ops/readiness_report.py` with `--audit-stream-capacity`, `--stream-bitrate-kbps`, `--stream-target-listeners` and `--stream-usable-uplink-kbps`. See [Stream egress capacity audit](STREAM-CAPACITY-AUDIT.md). This is a planning estimate, not a concurrent-listener load test, monthly traffic/billing estimate or proof of public audio/uptime.


## RF983 Cloud network egress accounting

Set `RF983_NETWORK_INTERFACE` in `/etc/rf983/rf983.env` to the real outbound interface and enable the installed `rf983-egress.timer` to sample local TX counters every 15 minutes. The one-shot service runs as `rf983`, writes its private state under `/var/lib/rf983`, and is included in host bootstrap plus both static and effective systemd audits. It measures all traffic on the interface, not only RF983 audio; the 30-day projection is not measured billing usage or quota enforcement. See [Network egress monitor](NETWORK-EGRESS-MONITOR.md).


## RF983 Cloud runtime telemetry readiness gate

After refreshing `/var/lib/rf983/cloud-host-snapshot.json`, run
`python3 ops/readiness_report.py --audit-cloud-runtime --require-running --json`.
The opt-in gate requires fresh host and egress telemetry, memory below 90%,
disk below 85%, active Nginx/Icecast/RF983 core services and a matching
`RF983_NETWORK_INTERFACE`. It is read-only and fail-closed; the host snapshot
is refreshed manually and the check does not prove public audio or uptime.
See [Cloud runtime telemetry readiness](READINESS-REPORT.md#part-24--live-rf983-cloud-telemetry-readiness-gate).

## Full media catalogue readiness gate

Use `python3 ops/readiness_report.py --audit-catalogue --json` before launch or after a media-library update. It invokes the read-only `catalogue_intelligence.py` audit against `RF983_AUTOMATION_DB` and `RF983_MEDIA_ROOT` from the configured environment. The gate fully probes/decodes files, reconciles catalogue references, and reports unsafe/missing paths, duplicate content hashes, orphan files, duration mismatches and empty playlists. Catalogue errors or audit execution failures block readiness; warnings are retained in the report.

The check is opt-in, bounded by `--catalogue-timeout` (default 30 seconds per file, maximum 180) and `--catalogue-max-files` (default 10,000, maximum 100,000). It does not change the catalogue or media. Language labels are not verified by speech recognition, and this check does not establish licensing or editorial approval.


## Unified RF983 Cloud egress readiness

Run `python3 ops/readiness_report.py --audit-cloud-egress --cloud-egress-interface eth0 --cloud-egress-usable-uplink-kbps MEASURED_KBPS --json` to include fresh local TX-counter evidence and measured-uplink listener-capacity planning in the unified fail-closed readiness report. Use the actual outbound interface and the same state file configured for the egress monitor. The first sample is only a baseline; run the monitor again after a fresh interval. The default maximum sample age is 15 minutes. This check is read-only and does not prove concurrent listener capacity, billing/quota status, public audio or uptime.

## Public DNS and TLS certificate audit

Run `python3 ops/public_tls_audit.py --hostname radio.example.org --json`
from a trusted administrative machine after configuring the real public
hostname. This read-only check verifies DNS answers, system CA trust, TLS
hostname validation and the certificate renewal safety window. It requires
TLS 1.2 or newer and defaults to a 21-day remaining-validity threshold. It
does not modify DNS or certificates and does not prove public audio, uptime
or listener capacity. See [Public DNS and TLS audit](PUBLIC-DNS-TLS-AUDIT.md).


## Operational acceptance evidence verification

After a full acceptance run, independently verify its private evidence bundle:

```sh
python3 ops/verify_operational_acceptance.py \
  /var/lib/rf983/acceptance/acceptance-YYYYMMDDTHHMMSSffffffZ
```

The verifier checks the GO/NO_GO summary and all ten fixed evidence artifacts against their SHA-256 manifest, including host-clock and public-audio watchdog evidence. It is read-only, rejects unsafe files and manifest path injection, and does not establish evidence provenance or continuing service health. See [Operational acceptance evidence verification](OPERATIONAL-ACCEPTANCE-EVIDENCE.md).

## Media rights and broadcast eligibility

Run `python3 ops/media_rights.py --database /var/lib/rf983/automation.sqlite3 --registry /etc/rf983/media-rights.json --territory IN --json-out /var/tmp/rf983-rights-audit.json` before enabling new catalogue assets. The same audit is now a mandatory seventh evidence gate in the automated production release pipeline: every enabled track and news item must have current broadcast permission for India, or the release decision is NO_GO. It is read-only and checks supplied metadata; it does not validate contracts or provide legal clearance. See [Media rights governance](MEDIA-RIGHTS-GOVERNANCE.md).

## RF983 host firewall policy audit

Run `python3 ops/firewall_audit.py --json` on the RF983-controlled host before opening public services. The read-only, fail-closed UFW audit requires active firewall status, default-deny incoming/routed policy, and explicit inbound TCP allow/limit rules only for the configured SSH port plus HTTP/HTTPS. It rejects broad service aliases, unexpected ports (including Icecast and the control API), UDP rules and forwarding allows. Use `--ssh-port` when SSH uses a non-default port. It never changes firewall rules; verify SSH access before any manual firewall change. This audits UFW's reported policy only, not raw nftables/iptables rules or upstream provider firewalls. See [UFW host firewall policy audit](FIREWALL-AUDIT.md).


## Runtime media-rights enforcement

Set `RF983_REQUIRE_MEDIA_RIGHTS=1` and configure the private registry path and territory in the service environment to make the continuous playout process enforce broadcast permissions before decoding each selected item. The audit is station-wide and fail-closed: any enabled asset with missing, expired, inactive or out-of-territory rights blocks playout. See [Media rights governance](MEDIA-RIGHTS-GOVERNANCE.md). The example remains disabled for development compatibility; production operators must enable it after independently verifying the actual agreements.

## Unified disaster-recovery inventory

Run `python3 ops/unified_disaster_recovery_audit.py --json` to verify every recognized state ZIP and media TAR backup, evaluate freshness and retention, and report source/backup filesystem separation. The audit is read-only and fails closed on missing, corrupt, unsafe, stale or future-dated archives. Same-filesystem placement is a warning unless `--require-separate-filesystems` is selected. See [Unified disaster-recovery audit](UNIFIED-DISASTER-RECOVERY-AUDIT.md).


## Independent recovery replica verification

Use `recovery_replica_audit.py` to fail closed unless the latest engine-state
and media archives have fresh, byte-identical, owner-only copies on an
RF983-controlled mounted filesystem distinct from both local backup source
devices. Configure `RF983_RECOVERY_REPLICA_ROOT` and run
`python3 ops/recovery_replica_audit.py --json`. This is read-only and does not
perform replication. A separate mount/device is not proof of off-host
placement or independent administration; see
[Independent recovery replica audit](RECOVERY-REPLICA-AUDIT.md).


## Unified disaster-recovery verification in readiness

The readiness report can optionally verify both state ZIP backups and media TAR backups in one pass, including every recognized archive's manifest/checksum, owner-only permissions, freshness, retention and source/backup filesystem separation. This is a read-only audit and is intentionally opt-in:

```sh
python3 ops/readiness_report.py --audit-disaster-recovery --json
```

By default it checks state archives under `/var/backups/rf983/state` and media archives under `/var/backups/rf983/media`. Override the state path with `--state-backup-directory`; the existing `--backup-directory` selects the media archive directory. Policy flags control freshness and retention. Add `--require-separate-backup-filesystems` to turn same-device placement from a warning into a hard NO_GO. Source paths are read from `RF983_DATA_DIR` and `RF983_MEDIA_ROOT` in the protected runtime environment.

This does not create backups, restore data, prove an off-host copy, or certify recovery after total host loss. It supplements rather than replaces the independent restore drills and production release gate.

## Restore rollback integrity rehearsal

The isolated backup recovery drill also injects a controlled failure on the
second file replacement in its private temporary workspace. It verifies that
the first replacement is rolled back, the original JSON and SQLite targets
remain byte-identical, and temporary stage/rollback files are cleaned up.
Run it with the same `ops/backup_recovery_drill.py` command above. This tests
handled process-level failures only; it does not prove crash-atomicity across
two files or simulate host/power/storage failure.


## Public website deployment audit

Before launch, audit the deployed static website document root with
python3 ops/website_deployment_audit.py --site-root /var/www/rf983 --json.
It verifies required local assets, rejects third-party hosted runtime assets,
checks the public HTTPS stream/API configuration and detects credential-like
keys in browser-delivered config. It is read-only and does not test DNS, TLS,
API responses or live audio. See
[Public website deployment audit](WEBSITE-DEPLOYMENT-AUDIT.md).


## Ordered December 27 launch acceptance

Use [Launch acceptance](LAUNCH-ACCEPTANCE.md) and run `python3 ops/launch_acceptance.py --site-root /var/www/rf983` as the dedicated RF983 account with the protected runtime environment loaded. The command runs the deployed website audit first and starts the existing full operational acceptance only after the static website gate passes. It does not start or configure services. See the document for the complete command, exit codes and evidence limits.

## Runtime status acceptance

See [Runtime status evidence validation](RUNTIME-STATUS-ACCEPTANCE.md). The host acceptance check rejects relative, symlinked, oversized, malformed or non-regular runtime status files before trusting the playout heartbeat. This is not proof of public audio; the independent public listener and audio decode release checks remain mandatory.


## December 27 launch-day evidence freshness

After the ordered launch acceptance run, validate its saved JSON with
`python3 ops/launch_day_gate.py /absolute/path/to/launch-acceptance.json`.
The default two-hour freshness window and strict report consistency checks
prevent a stale or contradictory GO report from being reused at cutover.
This is a read-only final-decision guard, not a replacement for live
acceptance. See [Launch-day evidence gate](LAUNCH-DAY-EVIDENCE-GATE.md).


## Boot service activation audit

After manually enabling the RF983 services on the actual Linux host, run `python3 ops/service_activation_audit.py --json`. This read-only, bounded check requires the four RF983 daemons plus local Icecast and Nginx to be enabled at boot and currently running. It never changes service state. A pass is point-in-time only; complete the separate public website/API/audio and sustained-stream acceptance checks before any broadcast. See [Host service activation audit](SERVICE-ACTIVATION-AUDIT.md).
