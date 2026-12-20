# RF983 RADIO — Linux self-hosted deployment preparation

This guide prepares the RF983 control plane and continuous playout services
for an RF983-controlled Linux host. The engine can publish audio through its
persistent FFmpeg/Icecast runtime when a real Icecast source, valid media
library and playout configuration are supplied. This repository does not
provision the host, public IP, domain, TLS certificate, Icecast instance or
credentials.

For the self-hosting policy, host prerequisites and fail-closed local check,
see [Self-hosted deployment](SELF-HOSTED-DEPLOYMENT.md). For persistent
storage, backup, restore and stream acceptance, see
[Part 3 Operations Runbook](PART3-OPERATIONS.md).

## Requirements

- RF983-controlled Debian/Ubuntu-like Linux host (target OS/version still needs validation).
- Python 3.10+ (3.11+ recommended), FFmpeg/ffprobe, Icecast 2 and Nginx.
- Dedicated unprivileged rf983 service account.
- Repository checked out at /opt/rf983/Broadcast-Engine.
- Persistent writable data at /var/lib/rf983 and media at /var/lib/rf983/media.
- Private backup directory at /var/backups/rf983.
- Website files served locally from /var/www/rf983.

## Persistent environment contract

Copy ops/rf983.env.example to /etc/rf983/rf983.env. Generate the operator
token locally and configure a private Icecast source URL. Keep the populated
file root-owned and mode 0600. Important paths:

- RF983_STATE_FILE=/var/lib/rf983/state.json
- RF983_AUTOMATION_DB=/var/lib/rf983/automation.sqlite3
- RF983_MEDIA_ROOT=/var/lib/rf983/media
- RF983_BACKUP_DIR=/var/backups/rf983
- RF983_PLAYOUT_STATUS_FILE=/var/lib/rf983/playout-status.json
- RF983_RUNTIME_STATUS_FILE=/var/lib/rf983/runtime-status.json

Generate a token on the host with
python3 -c 'import secrets; print(secrets.token_urlsafe(48))'.
Never put tokens, Icecast passwords, TLS keys or credential-bearing URLs in
Git, chat, issue comments or logs.

## Service boundaries

- Bind the RF983 control API to 127.0.0.1:8783.
- Bind Icecast source/admin interfaces privately. Nginx should expose only the listener mount at public /stream.
- Serve the public website locally with Nginx and proxy only /api/live, /api/public/* and /stream.
- Do not proxy /operator or /api/v2/* publicly. The current shared bearer token is not a complete browser session model.
- Set RF983_PUBLIC_WEB_ORIGINS to the exact deployed website origin. Same-origin hosting is preferred.
- Review TLS, firewall, rate limiting, operator access and security headers before public exposure.

The example Nginx site is ops/nginx-rf983.conf.example. Replace the
example hostname and certificate paths. The template intentionally blocks
the Operator Studio/API and Icecast admin endpoints. It is not a substitute
for target-host Nginx syntax validation or a security review.

## Self-hosted preflight

After installing the host packages, creating persistent directories and
starting Icecast, run the self-hosted preflight as the RF983 service account:

sudo -u rf983 sh -c 'set -a; . /etc/rf983/rf983.env; set +a; python3 ops/self_hosted_preflight.py'
python3 ops/self_hosted_preflight.py --json

This checks local prerequisites and private/local Icecast source configuration.
A pass does not prove public reachability, TLS correctness, decoded listener
audio, available capacity or continuous uptime.

## Startup and recovery

Install and validate the service units from ops/ for the control API,
continuous playout, independent monitor, stream watchdog and backup timer.
Enable the required services with systemd and verify each after a reboot.
Use deployment preflight, media audit, production gate and independent
listener decode tools. A running control API is not proof of on-air audio.

## Backups

The integrity-checked backup bundle includes JSON state and an SQLite online
snapshot. It does not automatically include the media library or provide
off-host disaster recovery. Define and test a separate media backup plan on
RF983-controlled storage before launch. Verify bundles before restore and
perform restores only in a maintenance window.

## Verification still required

- Run all engine and operations tests on supported Python versions.
- Validate Icecast configuration, local source authentication and listener mount.
- Validate Nginx syntax, TLS certificate chain and public firewall from the target host.
- Run independent FFmpeg audio decode against the actual public listener.
- Test playout, watchdog, monitor and backup recovery after process failure and reboot.
- Test sustained audio, schedule transitions and conservative concurrent listeners.
- Block non-essential outbound service-provider traffic and confirm the station continues without hosted third-party application services.
- Confirm actual hosting, bandwidth, storage and domain costs before claiming ₹0.

No deployment or 24/7 reliability claim should be made based only on these
configuration files or passing unit tests.
