# RF983 RADIO — Part 3 Operations Runbook

## Scope and honest service boundary

This runbook hardens the existing Linux-host control-plane deployment. The current `engine/server.py` still reports `audio_pipeline=not_connected`; it does not publish audio. These controls improve deployment safety and data recoverability, but they do not create a live radio stream.

## Persistent directory contract

Use one persistent data root owned by the `rf983` service account:

- `/var/lib/rf983/state.json` — control API JSON state.
- `/var/lib/rf983/automation.sqlite3` — Part 2 SQLite catalogue and schedules.
- `/var/lib/rf983/media/` — media root referenced by the automation catalogue.
- `/var/backups/rf983/` — private backup bundles.

The environment file must set `RF983_AUTOMATION_DB`, `RF983_MEDIA_ROOT`, `RF983_STATE_FILE`, and `RF983_BACKUP_DIR`. Without an explicit database path, the automation module defaults under the source checkout; that is incompatible with the systemd unit's read-only application filesystem.

## One-time host preparation

Run only after a zero-cost VM has been approved and the OS reviewed. These commands assume Debian/Ubuntu and the documented checkout path.

```sh
sudo useradd --system --home /var/lib/rf983 --shell /usr/sbin/nologin rf983
sudo install -d -o root -g rf983 -m 0750 /etc/rf983
sudo install -d -o rf983 -g rf983 -m 0750 /var/lib/rf983
sudo install -d -o rf983 -g rf983 -m 0750 /var/lib/rf983/media
sudo install -d -o rf983 -g rf983 -m 0700 /var/backups/rf983
sudo install -o root -g rf983 -m 0640 ops/rf983.env.example /etc/rf983/rf983.env
sudoedit /etc/rf983/rf983.env
```

Generate the operator token on the host with `python3 -c 'import secrets; print(secrets.token_urlsafe(48))'`. Never place the token in Git, chat, shell history, issue comments or logs. The API must remain on `127.0.0.1`; do not expose it directly to the internet.

## Preflight

Run as the service account after creating directories and setting the environment file:

```sh
sudo -u rf983 sh -c 'set -a; . /etc/rf983/rf983.env; set +a; python3 /opt/rf983/Broadcast-Engine/ops/deployment_preflight.py'
```

The check validates loopback binding, port range, token presence/length without printing it, CORS origin shape, and persistent path accessibility. It deliberately rejects a public bind address.

## Install the control service

```sh
sudo install -o root -g root -m 0644 ops/rf983-control.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now rf983-control.service
sudo systemctl status rf983-control.service
python3 ops/control_api_check.py
```

The control API check is not a stream check. `--require-audio` must fail until a real audio pipeline is implemented and the health contract is updated.

## Install scheduled integrity-checked backups

The backup bundle contains the JSON state file and a SQLite online-backup snapshot. It includes a manifest with SHA-256 digests and file sizes. It does not contain the media library; media must be backed up separately after a licensed-content and storage plan is approved.

```sh
sudo install -o root -g root -m 0644 ops/rf983-backup.service /etc/systemd/system/
sudo install -o root -g root -m 0644 ops/rf983-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now rf983-backup.timer
sudo systemctl start rf983-backup.service
sudo systemctl list-timers rf983-backup.timer
```

Bundles are written with mode 0600 and retention defaults to 14. The timer runs daily with a randomized delay. The backup service has read-only access to the data root and write access only to the backup directory.

## Verify and restore

Verify a bundle without changing live files:

```sh
sudo -u rf983 python3 ops/restore_bundle.py /var/backups/rf983/FILE.zip --verify-only
```

Restore only during a maintenance window, with the service stopped:

```sh
sudo systemctl stop rf983-control.service
sudo -u rf983 python3 ops/restore_bundle.py /var/backups/rf983/FILE.zip
sudo systemctl start rf983-control.service
python3 ops/control_api_check.py
```

The restore replaces the two files individually and is not a cross-file transaction. Stop the service first and verify both API health and automation data after restoration. Keep an independent copy of a known-good bundle before any restore.

## Stream soak test

Once Part 2 supplies a real public listener URL, run one long-lived HTTP connection:

```sh
STREAM_URL='https://YOUR-REAL-LISTENER-URL' python3 ops/stream_soak_test.py --duration 3600 --timeout 15 --report /tmp/rf983-soak.json
```

The tool reports bytes, average transfer rate, elapsed time and one connection. It checks continuity of byte delivery only; it does not decode MP3/AAC, validate programme metadata, or establish listener capacity. Use a real decoder and separate concurrent-listener tests before launch.

## Security and operational gates

- Keep the operator API loopback-only until a reviewed TLS proxy, operator identity/session model, rate limiting, audit logging and CSRF protections are implemented.
- Do not expose the shared bearer-token API directly to a browser.
- Do not commit populated environment files, source passwords, keys or media credentials.
- Restrict host firewall ingress to the required public listener and TLS proxy only after those services exist.
- Monitor disk space, backup success, service restart count, process memory, CPU and egress.
- A successful control API health response does not imply audio is on air.
- No deployment, audio continuity, recovery, listener-load or 24/7 claim is valid until tested on the actual host with the actual stream.

## Part 3 evidence checklist

| Check | Evidence required |
|---|---|
| Host preflight | Clean preflight output with secrets redacted |
| Service boot/restart | systemd status and restart test |
| Persistent DB path | automation DB resolves under `/var/lib/rf983` |
| Backup creation | timestamped ZIP, mode 0600 |
| Backup integrity | `restore_bundle.py --verify-only` succeeds |
| Restore | restore to a disposable test directory and verify rows/state |
| Stream continuity | timed soak report from a real listener URL |
| Audio correctness | independent decode/playback test |
| Concurrent listeners | load-test results and resource metrics |
| Long-duration operation | timestamped soak and recovery evidence |

