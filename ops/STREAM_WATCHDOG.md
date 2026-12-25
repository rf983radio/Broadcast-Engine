# RF983 RADIO — Continuous public-stream watchdog

## What it does

`stream_watchdog.py` runs repeated, independent listener-side FFmpeg decode
samples. It publishes a private atomic status snapshot and appends state-change
incidents to a local JSON Lines event log. It is deliberately local-only:
there are no webhooks, hosted alerting dependencies or outbound notification
calls. RF983's runtime must remain independent of third-party services.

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
export RF983_PUBLIC_STREAM_URL='https://YOUR-PUBLIC-LISTENER/stream'
python3 ops/stream_watchdog.py \
  --interval 30 --sample-duration 8 --timeout 20 \
  --failure-threshold 2 --recovery-threshold 2 \
  --status /var/lib/rf983/watchdog-status.json \
  --events /var/log/rf983/watchdog-events.jsonl
```

Do not put credentials or tokens in the URL. Query parameters, embedded
credentials, fragments, malformed ports and non-HTTP(S) URLs are rejected
before FFmpeg is started. This also prevents secret-bearing URLs from appearing
in the FFmpeg process command line.

## Files and security

- Status is atomically replaced and created with mode 0600.
- Event log is append-only JSONL, created with mode 0600, and fsynced after
  each transition.
- Status and event paths must be absolute and must not contain symbolic links;
  existing targets must be regular files.
- Event-log appends use no-follow open semantics where the operating system
  supports them, verify the opened target is a regular file, and handle partial
  writes.
- The public stream URL is not written to status or incident events.
- FFmpeg stderr is deliberately suppressed from reports to avoid leaking
  endpoint details.
- Non-finite timing and silence thresholds are rejected rather than passed to
  FFmpeg or the scheduler.

Ensure the service account can write to both parent directories. Use logrotate
for the event log; do not rotate it while a writer is in the middle of a write.

## Operational interpretation

The watchdog verifies decodable audio from one independent listener connection
per sample. It does not prove every listener can connect, measure capacity,
validate now-playing metadata, or certify 24/7 uptime.

A failed listener probe may be caused by DNS, routing, TLS, firewall, the
streaming server, or the publisher. The watchdog deliberately does **not**
restart the publisher automatically: an external listener failure alone is
insufficient evidence that restarting the local publisher is safe. Record
transitions locally and route them through RF983's own operator procedures.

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


## Filesystem write integrity

The watchdog writes its JSON status snapshot and append-only transition log through
directory descriptors on POSIX hosts. Each parent directory is opened with
no-follow semantics, and any missing directory is created relative to the
already-open parent. Temporary status files are created exclusively in the
pinned directory, flushed, and atomically replaced there; the directory itself
is synced after replacement. Event-log appends use the same pinned directory
and reject symbolic-link and hard-link targets.

This closes the parent-directory symlink-swap window left by checking a path
before using ordinary pathname-based writes. The Windows/local-development
fallback retains conservative path validation but does not provide the same
POSIX directory-descriptor race guarantees. Production deployment is expected
to use the supported Linux/systemd host.

These protections do not prove that the stream is live or audible; the watchdog
must still produce fresh decoded-audio evidence, and launch acceptance must
independently verify the public listener path.
