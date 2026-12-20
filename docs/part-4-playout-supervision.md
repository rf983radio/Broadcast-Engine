# Part 4 — Playout supervision and deployment acceptance

## Purpose

Part 4 makes the existing single-source FFmpeg/Icecast playout process safer
to deploy. It adds a fail-closed preflight, a dedicated systemd unit and
operator acceptance steps. It does not create another station, stream or
player, and it does not provision an Icecast server or hosting account.

## Preflight

The service runs `ops/playout_preflight.py` before starting. It verifies the
credentialed Icecast source URL shape without printing credentials; the
default playlist ID; FFmpeg and its `libmp3lame` encoder; the automation
database and media root; enabled tracks in the default playlist; every
referenced media file's existence, non-zero size and containment under the
media root; and a writable status directory. It accepts the shared status
path used by the live bridge (`RF983_LIVE_STATUS_FILE`) or the existing
playout status path (`RF983_PLAYOUT_STATUS_FILE`).

## Environment

The protected host environment must include:

```sh
RF983_ICECAST_SOURCE_URL=icecast://source:REDACTED@127.0.0.1:8000/rf983
RF983_DEFAULT_PLAYLIST_ID=YOUR_EXISTING_PLAYLIST_ID
RF983_AUTOMATION_DB=/var/lib/rf983/automation.sqlite3
RF983_MEDIA_ROOT=/var/lib/rf983/media
RF983_LIVE_STATUS_FILE=/var/lib/rf983/live_status.json
```

Keep the environment file root-owned with mode 0600. Never commit the real
Icecast source password.

## systemd service

The unit expects Linux with systemd, an unprivileged `rf983` account, FFmpeg
with `libmp3lame`, the repository at `/opt/rf983/Broadcast-Engine`, persistent
data at `/var/lib/rf983`, and the protected environment file at
`/etc/rf983/rf983.env`.

```sh
sudo install -o root -g root -m 0644 ops/rf983-playout.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now rf983-playout.service
sudo systemctl status rf983-playout.service
sudo journalctl -u rf983-playout.service -n 100 --no-pager
```

The service restarts on failure after five seconds and has a finite systemd
start limit. Repeated failure eventually requires operator intervention.
FFmpeg starting is not proof that Icecast accepted the source connection.

## One-command acceptance report

After configuration, run:

```sh
STREAM_URL=https://YOUR_PUBLIC_ICECAST_HOST/rf983 \
python3 ops/host_acceptance.py --require-audio
```

The report combines playout preflight, fresh active runtime status, control
API health and an independent public stream byte check. It exits non-zero if
any required gate fails. It omits command output that could contain private
host details. Use `--require-audio` only after the live-status bridge is
merged and the control API reports a connected audio pipeline.

## Acceptance checklist and limits

1. Run preflight under the actual `rf983` account.
2. Confirm the service is active and runtime status is fresh.
3. Request the public Icecast mount from an independent network.
4. Decode a captured stream sample with FFmpeg and confirm valid audio.
5. Run stream soak and listener smoke tests from the operations runbook.
6. Reboot a disposable host and confirm service recovery and backup timers.
7. Record OS/version, FFmpeg version, timestamps and failures.

A fresh local heartbeat is not proof of listener playback. A successful HTTP
response is not proof of valid audio. A passing preflight is not production
readiness certification. Real Icecast, reboot, sustained-stream and independent
listener tests remain required on the target host.
