# Part 4 — Runtime observability and supervised playout

## Scope

Part 4 adds a credential-free runtime status contract, atomic heartbeat
snapshots, a health-check command and a hardened systemd unit for the existing
single-source playout process. It does not add a second stream, source, or
listener endpoint.

## Runtime status contract

The playout process writes `RF983_RUNTIME_STATUS_FILE` (default:
`RF983_DATA_DIR/runtime-status.json`). Writes use a temporary file, fsync and
atomic replacement. The snapshot contains:

- `service`: `rf983-playout`
- `state`: starting, connected, buffering, playing, idle, degraded or stopped
- `updated_at`: UTC ISO timestamp
- `sequence`: process-local increasing sequence number
- `publisher_pid`: local FFmpeg PID or null
- `current_item`: ID, kind and title, or null
- `last_error`: bounded non-secret diagnostic, or null

The source URL and source password are never written to the snapshot.
`GET /api/runtime-status` exposes this read-only snapshot for the public
website's service indicator. Missing/corrupt snapshots return offline/unknown
state rather than crashing the control API.

## Health check

From the repository root:

```sh
python ops/runtime_status_check.py --status-file /var/lib/rf983/runtime-status.json --max-age 20
```

The check succeeds only for connected/buffering/playing/idle states with a
fresh timestamp. It fails closed for offline, unknown, stopped, degraded,
malformed or stale status. A passing heartbeat proves the process recently
updated its local status; it does not prove that remote listeners can hear
audio. Pair it with `ops/stream_healthcheck.py` from an independent network.

## systemd service

Review `ops/rf983-playout.service` on the target Linux distribution. It
expects the dedicated `rf983` account, FFmpeg, the repository at
`/opt/rf983/Broadcast-Engine`, the environment file at
`/etc/rf983/rf983.env`, and writable persistent state under
`/var/lib/rf983`.

Add these values to the protected environment file:

```sh
RF983_ICECAST_SOURCE_URL=icecast://source:REDACTED@127.0.0.1:8000/rf983
RF983_DEFAULT_PLAYLIST_ID=YOUR_EXISTING_PLAYLIST_ID
RF983_RUNTIME_STATUS_FILE=/var/lib/rf983/runtime-status.json
```

Protect the file with root ownership and mode 0600. Never commit populated
credentials. The service restarts the process after failure, but repeated
failures are bounded by systemd's start limit; operator intervention is then
required.

Install after host-specific review:

```sh
sudo install -o root -g root -m 0644 ops/rf983-playout.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now rf983-playout.service
sudo systemctl status rf983-playout.service
```

## Validation boundary

Unit tests validate status serialization and heartbeat evaluation. They do not
validate Icecast credentials, actual audio continuity, stream metadata,
crossfades, public network reachability, listener capacity, host security or
24/7 reliability. Those require a real target host, Icecast instance, media
library and independent listener monitoring.
