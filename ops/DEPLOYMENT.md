# RF983 RADIO — Linux deployment preparation

This guide prepares the existing Python control API for a Linux host. It does
not deploy an audio pipeline: the current API reports
`audio_pipeline=not_connected`, and no public audio stream is implemented.

For persistent storage, preflight, scheduled backup, restore and soak testing,
see [Part 3 Operations Runbook](PART3-OPERATIONS.md).

## Requirements

- Debian/Ubuntu-like Linux host (target OS/version still needs validation).
- Python 3.10+.
- Dedicated unprivileged `rf983` service account.
- Repository at `/opt/rf983/Broadcast-Engine`.
- Persistent writable data at `/var/lib/rf983`.
- Private backup directory at `/var/backups/rf983`.

No VM has been provisioned and no provider account has been accessed.

## Persistent environment contract

Copy `rf983.env.example` to `/etc/rf983/rf983.env` and set a locally
generated operator token. The required paths are:

- `RF983_STATE_FILE=/var/lib/rf983/state.json`
- `RF983_AUTOMATION_DB=/var/lib/rf983/automation.sqlite3`
- `RF983_MEDIA_ROOT=/var/lib/rf983/media`
- `RF983_BACKUP_DIR=/var/backups/rf983`

The explicit SQLite path is important: the systemd service uses
`ProtectSystem=strict`, so the source checkout is read-only. Do not allow the
automation database to default into the application source tree.

## Control API service

The systemd unit runs `deployment_preflight.py` before the API. It rejects a
non-loopback bind, a missing/placeholder short token, invalid port/CORS values,
and inaccessible or non-persistent paths.

Install only after reviewing the unit against the target OS:

```sh
sudo install -o root -g root -m 0644 ops/rf983-control.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now rf983-control.service
sudo systemctl status rf983-control.service
python3 ops/control_api_check.py
```

A passing control API check is not proof that audio is on air. The optional
`--require-audio` check should fail until a real audio pipeline is connected.

## Backups and restore

Use `backup_bundle.py` and `rf983-backup.timer` for the preferred
integrity-checked backup of JSON state plus a SQLite online snapshot. The
older `backup_state.py` utility remains available for JSON-only backups.

See [Part 3 Operations Runbook](PART3-OPERATIONS.md) and
[Backup and recovery](BACKUP_RECOVERY.md). Bundles do not contain media files
and are not off-host until a separate secure destination is configured.

## Verification still required

- Run all unit and operations tests on the target Python versions.
- Install systemd units on a disposable VM and test boot/restart behaviour.
- Test scheduled backup, checksum verification and restore.
- Verify actual stream bytes and audio decoding after the audio pipeline exists.
- Run sustained and concurrent-listener tests and record evidence.
- Confirm the selected provider is genuinely ₹0 for the required workload.

No deployment or 24/7 reliability claim should be made based only on these
configuration files or a passing control API check.
