# RF983 RADIO — Part 3 Operations Runbook

## Scope and current service boundary

This runbook covers the self-hosted control plane and the separate continuous playout service. `engine/server.py` serves the operator/public API; `engine/playout.py`, supervised by `rf983-playout.service`, is the process that decodes scheduled media and publishes the single Icecast source. The API reports the local playout heartbeat separately from independent public-listener verification. A fresh `playing` heartbeat confirms the local media handoff only; it does not prove that listeners can decode the public stream.

## Persistent data contract

Use one persistent data root owned by the `rf983` service account:

- `/var/lib/rf983/state.json` — control API JSON state.
- `/var/lib/rf983/automation.sqlite3` — Part 2 SQLite catalogue, schedules and audit data.
- `/var/lib/rf983/media/` — media root referenced by the automation catalogue.
- `/var/backups/rf983/` — private JSON/SQLite state backup bundles.
- `/var/backups/rf983/media/` — separate weekly SHA-256-verified media archives.

The authenticated Broadcast Readiness Centre checks that a media archive exists and is no more than eight days old. This is a freshness check only; run `ops/media_backup.py verify` to validate its manifest and file checksums.

Set all five paths explicitly in `/etc/rf983/rf983.env`. The systemd control unit uses `ProtectSystem=strict`; the application checkout is read-only. The explicit SQLite path prevents the database from defaulting under the source checkout.

## One-time host preparation

Run only after a zero-cost VM has been approved and the OS reviewed. These commands assume Debian/Ubuntu and the documented checkout path.

```sh
sudo useradd --system --home /var/lib/rf983 --shell /usr/sbin/nologin rf983
sudo install -d -o root -g rf983 -m 0750 /etc/rf983
sudo install -d -o rf983 -g rf983 -m 0750 /var/lib/rf983
sudo install -d -o rf983 -g rf983 -m 0750 /var/lib/rf983/media
sudo install -d -o rf983 -g rf983 -m 0700 /var/backups/rf983
sudo install -d -o rf983 -g rf983 -m 0700 /var/backups/rf983/media
sudo install -o root -g rf983 -m 0640 ops/rf983.env.example /etc/rf983/rf983.env
sudoedit /etc/rf983/rf983.env
```

Generate the operator token on the host with `python3 -c 'import secrets; print(secrets.token_urlsafe(48))'`. Never put the token in Git, chat, shell history, issue comments or logs. Keep `RF983_HOST=127.0.0.1`; the preflight rejects a public bind address.

## Preflight and service startup

Run as the service account after creating directories and setting the environment file:

```sh
sudo -u rf983 sh -c 'set -a; . /etc/rf983/rf983.env; set +a; python3 /opt/rf983/Broadcast-Engine/ops/deployment_preflight.py'
sudo install -o root -g root -m 0644 ops/rf983-control.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now rf983-control.service
sudo systemctl status rf983-control.service
python3 ops/control_api_check.py
```

The control service runs its preflight automatically before starting. Enable the playout, monitor and watchdog services only after their own configuration checks pass. The control API health response is not a listener-audio acceptance test; use the independent watchdog and the production release gate for public audio evidence.

## Scheduled integrity-checked backups

The state bundle contains JSON state and a SQLite online-backup snapshot, with a manifest of SHA-256 digests and file sizes. It deliberately excludes media; the separate weekly media-backup service archives the configured media tree under `/var/backups/rf983/media`.

```sh
sudo install -o root -g root -m 0644 ops/rf983-backup.service /etc/systemd/system/
sudo install -o root -g root -m 0644 ops/rf983-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now rf983-backup.timer
sudo systemctl start rf983-backup.service
sudo systemctl list-timers rf983-backup.timer rf983-media-backup.timer
```

State bundles are mode 0600 and retention defaults to 14. The state timer runs daily at 02:20 host-local time with a randomized delay of up to 15 minutes. The backup service has read-only access to the data root and write access only to the backup directory. This is local backup, not off-host disaster recovery.

## Verify and restore

Verify a bundle without changing live files:

```sh
sudo -u rf983 python3 ops/restore_bundle.py /var/backups/rf983/FILE.zip --verify-only
```

Restore only during a maintenance window, with the service stopped:

```sh
sudo systemctl stop rf983-control.service rf983-playout.service
sudo -u rf983 python3 ops/restore_bundle.py /var/backups/rf983/FILE.zip
sudo systemctl start rf983-control.service rf983-playout.service
python3 ops/control_api_check.py
```

Restore stages both files and keeps private rollback copies of existing targets. If a replacement fails, it attempts to restore the previous pair (or remove a newly created target); if rollback cannot finish, it retains and reports the recovery-copy paths. This protects against handled process-level failures, not sudden power loss between the two renames. Stop both control and playout services throughout restore, then verify API health and automation data before returning to broadcast. Keep a known-good copy before any restore.

## Weekly media-library backup

The host bootstrap also installs `rf983-media-backup.service` and `rf983-media-backup.timer`. The timer runs weekly and stores a SHA-256-verified, uncompressed tar archive under `/var/backups/rf983/media`. Audio is generally already compressed, so the archive avoids an expensive second compression pass. Retention defaults to four archives.

```sh
sudo systemctl enable --now rf983-media-backup.timer
sudo systemctl start rf983-media-backup.service
sudo systemctl list-timers rf983-backup.timer rf983-media-backup.timer
python3 ops/media_backup.py verify /var/backups/rf983/media/FILE.tar
```

To restore, use a new destination directory; the utility refuses to overwrite an existing media tree:

```sh
sudo -u rf983 python3 ops/media_backup.py restore /var/backups/rf983/media/FILE.tar --destination /var/lib/rf983/media-restored
```

Verify the restored library and perform any cutover in a maintenance window. The archive remains on the same host/storage boundary; it does not protect against total host or disk loss. Keep a separately verified recovery copy on RF983-controlled offline or independently administered storage; do not add a hosted backup provider as a runtime dependency.

## Stream soak test

Once Part 2 supplies a real public listener URL, run one long-lived HTTP connection:

```sh
STREAM_URL='https://YOUR-REAL-LISTENER-URL' python3 ops/stream_soak_test.py --duration 3600 --timeout 15 --report /tmp/rf983-soak.json
```

The tool reports bytes, average transfer rate, elapsed time and one connection. It checks byte delivery only; it does not decode MP3/AAC, validate programme metadata or establish listener capacity.

## Concurrent-listener smoke test

After a real listener URL exists, test a small, bounded number of concurrent listener connections:

```sh
STREAM_URL='https://YOUR-REAL-LISTENER-URL' python3 ops/listener_load_test.py --listeners 5 --timeout 10 --read-bytes 4096 --report /tmp/rf983-listeners.json
```

The tool opens one short sample connection per worker and reports successful/failed connections, received bytes and response latency. The default is five and the hard limit is 100. Start conservatively; this is a connection smoke test, not a sustained capacity benchmark or audio decoder.

## Post-start runtime readiness audit

After enabling the control, playout, monitor and watchdog services plus both
backup timers, run the live runtime audit:

```sh
sudo python3 ops/readiness_report.py --require-running
sudo python3 ops/readiness_report.py --require-running --json
```

The optional runtime section verifies that all four long-running services and
both backup timers are active and enabled. It is read-only: it never starts,
stops, enables or restarts a unit. It is a point-in-time systemd state check,
not proof of decoded public audio, continuous uptime or listener capacity.
Run the production release gate separately against the real listener.

## Security and operational gates

- Keep the operator API loopback-only until a reviewed TLS proxy, operator identity/session model, rate limiting, audit logging and CSRF protections are implemented.
- Do not expose the shared bearer-token API directly to a browser.
- Do not commit populated environment files, source passwords, keys or media credentials.
- Monitor disk space, backup success, service restart count, process memory, CPU and egress.
- A successful control API health response does not imply audio is on air.
- No deployment, audio continuity, recovery, listener-load or 24/7 claim is valid until tested on the actual host with the actual stream.

## Part 3 evidence checklist

| Check | Evidence required |
|---|---|
| Host preflight | Clean preflight output with secrets redacted |
| Service boot/restart | systemd status and restart test |
| Persistent DB path | Automation DB resolves under `/var/lib/rf983` |
| Backup creation | Timestamped ZIP, mode 0600 |
| Backup integrity | `restore_bundle.py --verify-only` and `media_backup.py verify` succeed |
| Media restore | Verified archive restores into a new directory with relative paths preserved |
| Restore | Disposable restore test and verified rows/state |
| Stream continuity | Timed soak report from a real listener URL |
| Concurrent listeners | Listener smoke-test report plus host resource metrics |
| Audio correctness | Independent decode/playback test |
| Long-duration operation | Timestamped soak and recovery evidence |
