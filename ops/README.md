# RF983 Radio operational checks

## Point-in-time stream check

This utility performs a lightweight HTTP check against the configured audio
stream endpoint. It verifies a successful response and at least one byte; it
does not decode audio or prove continuous operation.

```sh
export STREAM_URL="https://your-real-listener-url"
python3 ops/stream_healthcheck.py
```

Optional timeout: `STREAM_CHECK_TIMEOUT` (default 10 seconds).

## Continuous stream soak check

After a real public listener URL exists, use one long-lived connection:

```sh
STREAM_URL="https://your-real-listener-url" python3 ops/stream_soak_test.py --duration 3600 --timeout 15 --report /tmp/rf983-soak.json
```

The report includes elapsed time, bytes received, average transfer rate and
connection count. It does not decode audio or test concurrent listeners.

## Host and recovery checks

See [Part 3 Operations Runbook](PART3-OPERATIONS.md) for deployment preflight,
systemd startup, integrity-checked backup, verify-only restore and the daily
backup timer. See [Backup and recovery](BACKUP_RECOVERY.md) for bundle format,
verification and recovery limitations.
