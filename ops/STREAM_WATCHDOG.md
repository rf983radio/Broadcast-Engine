# RF983 RADIO — Continuous public-stream watchdog

## What it does

`stream_watchdog.py` runs repeated, independent listener-side FFmpeg decode
samples. It publishes a private atomic status snapshot and appends state-change
incidents to a JSON Lines event log. Optional webhook notifications are sent
only when the health state changes.

Health states:
- `starting`: initial state before a successful sample.
- `healthy`: listener audio decodes successfully.
- `degraded`: a failure has occurred, but the configured failure threshold
  has not yet been reached.
- `offline`: consecutive failures reached the failure threshold.
- `recovering`: a successful sample occurred after an offline/degraded state,
  but the recovery threshold has not yet been met.
- `stopped`: the process received a shutdown signal and wrote its final state.

The default thresholds are two consecutive failures to declare offline and two
consecutive successful samples to declare recovery. This hysteresis reduces
flapping during transient network interruptions.

## Run

Install FFmpeg and Python 3.10+, then configure the public listener URL:

```sh
export STREAM_URL='https://YOUR-PUBLIC-LISTENER/mount'
python3 ops/stream_watchdog.py \
  --interval 30 --sample-duration 8 --timeout 20 \
  --failure-threshold 2 --recovery-threshold 2 \
  --status /var/lib/rf983/watchdog-status.json \
  --events /var/log/rf983/watchdog-events.jsonl
```

Optional notifications use a generic JSON webhook:

```sh
export RF983_ALERT_WEBHOOK='https://YOUR-ALERT-ENDPOINT'
```

The webhook receives state transitions only. Protect webhook URLs as secrets.
Notification failures do not stop monitoring.

## Files and security

- Status is atomically replaced and created with mode 0600.
- Event log is append-only JSONL and created with mode 0600.
- The public stream URL is not written to status or incident events.
- FFmpeg stderr is deliberately suppressed from reports to avoid leaking
  endpoint details or tokens.
- Store the URL and webhook in protected environment configuration, not Git.

Ensure the service account can write to both parent directories. Use logrotate
for the event log; do not rotate it while a writer is in the middle of a write.

## Operational interpretation

The watchdog verifies decodable audio from one independent listener connection
per sample. It does not prove every listener can connect, measure capacity,
validate now-playing metadata, or certify 24/7 uptime.

A failed listener probe may be caused by DNS, routing, TLS, firewall, the
streaming server, or the publisher. The watchdog deliberately does **not**
restart the publisher automatically: an external listener failure alone is
insufficient evidence that restarting the local publisher is safe. Route
incidents to an operator for diagnosis.

The watchdog is separate from the engine's local playout heartbeat. Compare
both signals during incident response:
- local playout healthy + public listener offline: investigate network,
  streaming server and mount exposure.
- local playout offline + public listener offline: investigate engine,
  scheduler, media and publisher.
- local playout healthy + public listener healthy: listener decode is currently
  succeeding, but this is not a long-duration availability guarantee.

## systemd

A sample unit is included at `ops/rf983-watchdog.service`. Review the
environment file, user, paths and public URL before enabling it. This service
runs the watchdog as a separate process; it does not replace the supervised
playout unit.
