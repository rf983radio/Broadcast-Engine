# Part 7 — Independent listener-path monitoring

Part 7 adds a small, dependency-free host monitor that runs independently of
the operator browser. Every cycle it evaluates three separate signals:

1. The local playout heartbeat is fresh and reports `playing`.
2. The local control API health endpoint confirms the engine sees active
   playout.
3. The configured public listener URL returns a bounded sample containing a
   recognised MP3 frame or Ogg signature.

All three must pass for the monitor to report `healthy`. Missing public stream
configuration fails closed; it is never silently treated as success. The
monitor does not print or persist the stream URL, credentials, or audio bytes.
Its JSON report is atomically replaced with mode 0600 and contains only check
names, short status messages, configuration-presence booleans and a bounded
transition history.

The history opens one incident when the monitor first observes a degraded
state, updates the occurrence count while that incident continues, and records
recovery after a previously observed degraded state becomes healthy. An
initial healthy sample is only a baseline and is not falsely logged as a
recovery. It retains at most 100 transitions. This
is local state, not an external alerting or paging service.

## Configuration

The service reads the existing protected `/etc/rf983/rf983.env`:

- `RF983_PLAYOUT_STATUS_FILE`: existing runtime heartbeat file.
- `RF983_PUBLIC_STREAM_URL`: public HTTP(S) listener endpoint (not the
  private Icecast source URL).
- `RF983_MONITOR_CONTROL_URL`: optional local health URL; defaults to
  `http://127.0.0.1:8783/health`.
- `RF983_MONITOR_TIMEOUT`: public stream probe timeout, default 8 seconds.
- `RF983_MONITOR_MAX_STATUS_AGE`: heartbeat age limit, default 30 seconds.
- `RF983_MONITOR_INTERVAL`: poll interval, default 30 seconds; 15–3600 only.
- `RF983_MONITOR_REPORT_FILE`: private report path, default
  `/var/lib/rf983/monitor-report.json`.

The service account must be able to read the heartbeat file and write the
report directory. Keep the environment file root-owned and mode 0600.

## Install and inspect

Copy `ops/rf983-monitor.service` to
`/etc/systemd/system/rf983-monitor.service`, then:

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now rf983-monitor.service
sudo systemctl status rf983-monitor.service
sudo cat /var/lib/rf983/monitor-report.json
```

For one cycle without installing the service:

```sh
python3 ops/continuous_monitor.py --once
```

A nonzero one-shot exit means at least one required signal failed. A running
service reports `healthy` or `degraded` in its private JSON file and emits
only a short state line to the service journal.

## Protected report destination

The report path must be absolute and must not contain symlink components. An
existing target must be a regular file. The monitor rejects a report path that
resolves to the same file as `RF983_PLAYOUT_STATUS_FILE`; this prevents a
configuration mistake from replacing the heartbeat that the monitor reads.
The destination is checked before prior history is read and again immediately
before the atomic report replacement. Keep the report directory writable only
by the RF983 service account.

## Scope and limitations

The Part 7 monitor's stream probe validates a bounded HTTP audio signature
sample; it does not decode audio. The separate continuous FFmpeg watchdog
decodes each public-listener sample and now applies a -50 dB silence detector.
It rejects a sample if one continuous silence interval exceeds the configured
limit (3 seconds by default; configure `RF983_WATCHDOG_MAX_SILENCE_SECONDS`
or the command-line override), even when FFmpeg successfully decodes the full
timeline. This detects a silent-but-valid encoded feed. It does not assess
loudness balance, clipping, programme content or editorial correctness.
This monitor does not send email, SMS, push notifications, or third-party
telemetry, and it does not automatically restart playout based on listener
checks. It is an independent observer, not a failover controller. Host install,
permissions, network reachability, and real listener tests remain necessary.

## Fail-closed configuration validation

Each monitoring cycle validates its configuration before probing. The heartbeat
path must be absolute. The control API URL must use HTTP(S) and resolve to a
loopback host (localhost, 127.0.0.1 or ::1); remote control URLs are rejected.
The public listener URL must be HTTP(S). Neither URL may contain embedded
credentials, a query string or a fragment. Invalid endpoints are not contacted
and their values are never copied into the report.

The monitor timeout must be finite and between 1 and 60 seconds. The maximum
heartbeat age must be an integer between 5 and 600 seconds. Invalid values
fall back to safe internal defaults for that cycle but add a failed
monitor_configuration check, so the report remains degraded and the one-shot
command exits nonzero. A failed configuration check can never be masked by
successful probes using fallback values.

This validation is intentionally local and read-only. It does not change the
service environment, repair a bad URL, restart services or establish public
endpoint availability.
