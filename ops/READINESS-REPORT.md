# Unified RF983 deployment readiness report

The readiness report combines four pre-activation checks into one decision:

1. Environment-file readability and safe permissions.
2. Control API environment and filesystem validation.
3. Host readiness (Python, FFmpeg MP3 encoder, Icecast, private source URL,
   service account paths and active Icecast service).
4. Installed eight-unit systemd service/timer static audit.

Run it after host preparation and before enabling the RF983 services:

```sh
sudo -u root python3 /opt/rf983/Broadcast-Engine/ops/readiness_report.py
sudo -u root python3 /opt/rf983/Broadcast-Engine/ops/readiness_report.py --json
```

The environment file parser accepts simple `KEY=value` entries only. It never
executes shell content or prints secret values. Process environment variables
override values from the file. The file must not be group-writable or
world-accessible; the normal bootstrap mode is `0640` (root:rf983).

A failed check blocks the overall ready result. Fix each reported issue and
rerun the report. It does not repair the host automatically.

## Post-activation runtime audit

After enabling the four long-running services and both persistent backup
timers, run the same report with `--require-running`:

```sh
sudo python3 /opt/rf983/Broadcast-Engine/ops/readiness_report.py --require-running
sudo python3 /opt/rf983/Broadcast-Engine/ops/readiness_report.py --require-running --json
```

This adds two live, read-only `systemctl` audits. The control API, playout,
independent monitor, watchdog, state-backup timer and media-backup timer must
all be active and enabled. The effective security audit also checks all six
loaded service configurations, including local drop-in overrides, service
identity, filesystem hardening, restart policy and exact writable/read-only
path boundaries. A missing property, timeout, inactive/disabled unit or policy
drift fails closed. Raw unit output is discarded; only pass/fail details are
reported. Nothing is restarted, enabled or changed.

See [Effective systemd security audit](EFFECTIVE-SYSTEMD-AUDIT.md) for details.

## Safety boundary

This report is read-only. It does not start/stop/enable services, edit
configuration, open firewall ports, configure DNS/TLS, contact external
services, decode public listener audio, or certify uptime. A READY result means
only that the included local checks passed at the time they ran.
