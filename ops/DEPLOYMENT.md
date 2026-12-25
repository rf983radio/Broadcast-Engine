# RF983 RADIO — Linux self-hosted deployment

This guide prepares the RF983 control plane and continuous playout services for an RF983-controlled Linux host. The engine can publish audio through its persistent FFmpeg/Icecast runtime when a real Icecast source, valid media library and playout configuration are supplied. The repository does not provision a cloud host, public IP, domain, TLS certificate, Icecast instance or credentials.

## Infrastructure ownership rule

Run the website, API, Icecast listener, playout, scheduler, monitoring and storage on infrastructure controlled by RF983. Do not make a third-party hosted radio provider, CDN, tunnel, database, backup service, analytics or monitoring SaaS a runtime dependency. Open-source packages installed locally are permitted. GitHub is the existing source collaboration location, not a runtime dependency; production must not need GitHub access to keep broadcasting.

See [the infrastructure blueprint](docs/self-hosted-infrastructure.md) for the topology and launch checks, [the host bootstrap guide](HOST-BOOTSTRAP.md) for controlled first-install preparation, and [the self-hosted deployment policy](SELF-HOSTED-DEPLOYMENT.md) for infrastructure ownership and network boundaries.

## Requirements

- RF983-controlled Debian/Ubuntu-like Linux host (target OS/version still needs validation).
- Python 3.10+ (3.11+ recommended), FFmpeg/ffprobe, Icecast and Nginx.
- Dedicated unprivileged rf983 service account.
- Repository checked out at /opt/rf983/Broadcast-Engine.
- Persistent writable data at /var/lib/rf983, media at /var/lib/rf983/media.
- Private backup directory at /var/backups/rf983.
- Website files served locally from /var/www/rf983.

## Persistent environment contract

Copy rf983.env.example to /etc/rf983/rf983.env, keep RF983_PRODUCTION_APPROVED=0 until the project owner has explicitly approved the production launch, set it to 1 only after that approval, set a locally generated operator token, configure the real Icecast source URL, and set RF983_PUBLIC_STREAM_URL to the public Nginx listener route `/stream` (which proxies to the private Icecast mount `/rf983.mp3`). Both independent monitoring services use this shared setting. Set RF983_PUBLIC_API_BASE_URL to the origin-only public API base; it must exactly match the deployed website's config.js apiBaseUrl and its origin must be included in RF983_PUBLIC_WEB_ORIGINS. Set RF983_PUBLIC_WEBSITE_URL to the actual deployed site URL for ordered launch acceptance. Keep the populated file root-owned as root:rf983 with mode 0640, matching the bootstrap installer; only root and the dedicated service group may read it. Important paths:

- RF983_STATE_FILE=/var/lib/rf983/state.json
- RF983_AUTOMATION_DB=/var/lib/rf983/automation.sqlite3
- RF983_MEDIA_ROOT=/var/lib/rf983/media
- RF983_BACKUP_DIR=/var/backups/rf983
- RF983_MEDIA_BACKUP_DIR=/var/backups/rf983/media
- RF983_PLAYOUT_STATUS_FILE=/var/lib/rf983/playout-status.json
- RF983_FAILOVER_PLAYLIST_ID (optional): existing continuity playlist ID used only when the active/default playlist has no tracks.
- RF983_INTRO_MEDIA_PATH (optional): relative path inside the media root for the RF983 station intro. When configured, it is scheduled at :00, :15, :30 and :45 Asia/Kolkata. Malayalam news at :00 and :30 has priority; the coincident intro plays immediately after the 10-minute bulletin. Missed intro slots coalesce to the latest quarter-hour boundary, and successfully completed slots are persisted to prevent restart duplicates.
- RF983_RUNTIME_STATUS_FILE=/var/lib/rf983/runtime-status.json
- RF983_PUBLIC_STREAM_URL=https://YOUR-RF983-HOST/stream
- RF983_PUBLIC_API_BASE_URL=https://YOUR-RF983-HOST
- RF983_PUBLIC_WEBSITE_URL=https://YOUR-RF983-HOST/

Generate the operator token on the host with python3 -c 'import secrets; print(secrets.token_urlsafe(48))'. Never put tokens, Icecast passwords, TLS keys or credential-bearing URLs in Git, chat, issue comments or logs.

## Service boundaries

- Bind the RF983 control API to 127.0.0.1:8783.
- Bind Icecast source/admin interfaces privately. Nginx should expose only the listener mount at the public /stream route.
- Serve the public website locally with Nginx and proxy only /api/live, /api/public/* and /stream.
- Do not proxy /operator or /api/v2/* publicly. The current shared bearer token is not a complete browser session model.
- Set RF983_PUBLIC_WEB_ORIGINS to the exact deployed website/API origins. For the recommended same-origin deployment, use the single RF983 public origin for both.
- Review TLS, firewall, rate limiting, operator access and security headers before public exposure.

The example Nginx site is ops/nginx-rf983.conf.example. Replace the example hostname and certificate paths. Do not deploy the example without review.

## Startup and recovery

The host acceptance command uses `RF983_PUBLIC_STREAM_URL` as its primary listener setting and accepts legacy `STREAM_URL` only as a fallback. An explicit `--stream-url` argument takes precedence. Before enabling the independent monitor and watchdog, replace RF983_PUBLIC_STREAM_URL with the actual public listener URL and verify it from a separate network. The monitor reads this setting directly; the watchdog accepts it as its primary URL and retains STREAM_URL as a backward-compatible fallback. Before ordered launch acceptance, set RF983_PUBLIC_API_BASE_URL and RF983_PUBLIC_WEBSITE_URL to the deployed endpoints; the launch gate checks the API value against config.js and the API origin against RF983_PUBLIC_WEB_ORIGINS.

Install and validate the service units from ops/ for the control API, continuous playout, independent monitor, stream watchdog and backup timer. Enable the required services with systemd and verify each after a reboot. Use the existing preflight, media audit, production gate and independent listener decode tools. A running control API is not proof of on-air audio.

## Backups

The daily integrity-checked state bundle includes JSON state and an SQLite online snapshot. A separate weekly media-backup timer writes an uncompressed tar archive with per-file SHA-256 verification to RF983-controlled `/var/backups/rf983/media`. The media archive rejects symlinks and unsafe paths and restores only into a new directory; it never overwrites the live library. Both backup types remain on the same host/storage boundary and are not off-host disaster recovery. Verify archives before restore and perform media cutovers only in a maintenance window.

## Verification still required

- Run all engine and operations tests on supported Python versions.
- Validate Icecast configuration, local source authentication and listener mount.
- Validate Nginx syntax, TLS certificate chain and public firewall from the target host.
- Run independent FFmpeg audio decode against the actual public listener.
- Test playout, watchdog, monitor and backup recovery after process failure and reboot.
- Test sustained audio, schedule transitions and conservative concurrent listeners.
- Block non-essential outbound service-provider traffic and confirm the complete station continues to operate without hosted third-party application services.
- Confirm actual hosting, bandwidth, storage and domain costs before claiming ₹0.

No deployment or 24/7 reliability claim should be made based only on these configuration files or passing unit tests.
