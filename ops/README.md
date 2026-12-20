# RF983 Radio stream health check

This utility performs a lightweight HTTP check against the configured audio
stream endpoint. It uses only the Python standard library.

## Configure

Linux/macOS:

```sh
export STREAM_URL="https://your-stream-host.example/live"
python3 ops/stream_healthcheck.py
```

Windows PowerShell:

```powershell
$env:STREAM_URL = "https://your-stream-host.example/live"
python ops/stream_healthcheck.py
```

Optional timeout in seconds: set `STREAM_CHECK_TIMEOUT` (default: `10`).

## Exit codes

- `0`: HTTP success and at least one response byte received.
- `1`: request failed, non-success HTTP status, or empty response.
- `2`: `STREAM_URL` is missing.

## Limitations

This is a point-in-time endpoint check. It does not verify audio decoding,
programme scheduling, metadata correctness, listener capacity, or 24/7 uptime.
A successful result is not proof of broadcast readiness.

The actual stream URL must be supplied by the completed audio pipeline before
this check can be run against production.

## Backup and recovery

See [BACKUP_RECOVERY.md](BACKUP_RECOVERY.md) for the coordinated JSON + SQLite
backup bundle, checksum verification, restore procedure and operational limits.

Create a backup with `python3 ops/backup_bundle.py`; restore with
`python3 ops/restore_bundle.py <bundle.zip>` after stopping the service.

## Media audit and deployment preflight

See [MEDIA_AND_PREFLIGHT.md](MEDIA_AND_PREFLIGHT.md) for the FFmpeg-backed
media decode audit and the deployment prerequisite checker. Run
`python3 ops/preflight.py` before deployment and
`python3 ops/media_audit.py /path/to/media` to inspect the media library.
