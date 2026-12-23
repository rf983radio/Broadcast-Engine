# RF983 RADIO — self-hosted deployment

## Non-negotiable infrastructure policy

The production radio stack is designed to run on servers that RF983 owns or
directly administers. Do not create accounts with managed radio-streaming,
managed database, hosted monitoring, serverless, or third-party cloud-platform
providers for this project. Do not point the playout publisher at a hosted
streaming provider.

Use host-installed open-source software instead:

- Linux + systemd for service supervision.
- Python for the control and automation services.
- FFmpeg/ffprobe for media decode and MP3 encoding.
- Icecast installed on the RF983-controlled host for the listener mount.
- SQLite on the persistent local data volume.
- Local systemd timers and log files for backups and monitoring.

This policy is an architecture constraint, not a claim that a server, power,
internet transit, public IP address or domain registration is free. Public
reachability requires an internet connection and an address/domain controlled
by RF983. The project must not be declared ₹0 until the actual hosting and
network arrangement is verified to have no incremental charge.

## Supported topology

For the initial single-host installation, keep the source and control planes
on the same Linux server:

```text
Public listeners
      |
      v
RF983-controlled public network address
      |
      +---- Nginx TLS reverse proxy :443
              |
              +---- /stream -> loopback Icecast :8000 /rf983.mp3
              |
              +---- /api/live and /api/public/* -> loopback API :8783
      |
      +---- FFmpeg playout publisher -> loopback Icecast source
      |
      +---- SQLite + media + status + local backups
```

The Icecast source endpoint in `RF983_ICECAST_SOURCE_URL` must resolve to
loopback, a private LAN address, or a `.local` host. The self-hosted preflight
rejects public Internet addresses and ordinary hosted-provider hostnames for
the source connection. The control API must remain on loopback.

## Host prerequisites

- Debian or Ubuntu Linux with systemd (validate the exact release before use).
- A dedicated `rf983` service account.
- Python 3.10 or newer.
- FFmpeg with `libmp3lame`, ffprobe and Icecast 2 installed from the OS
  distribution's package repository.
- Persistent storage for media, SQLite, runtime state and backups.
- Firewall rules controlled by the host administrator.

No external application account, managed cloud control panel or hosted radio
account is required by this topology.

## Configure the host

Follow [Host bootstrap](HOST-BOOTSTRAP.md) to preview and prepare the service
account, persistent directories and systemd unit installation. Then configure
`/etc/rf983/rf983.env` from `ops/rf983.env.example`. Generate the operator
token locally on the host:

```sh
python3 -c 'import secrets; print(secrets.token_urlsafe(48))'
```

The bootstrap installs the environment file as `root:rf983` mode `0640`. Set `RF983_PUBLIC_STREAM_URL` in that file to the actual public Nginx listener route (`https://YOUR-RF983-HOST/stream`) before enabling the independent monitor or watchdog. Nginx maps this public route to the private Icecast mount `/rf983.mp3`; keep the Icecast source URL on that internal mount. Both services use this shared URL; the watchdog also accepts legacy `STREAM_URL` as a fallback.

Set `RF983_PUBLIC_API_BASE_URL` to the origin-only public API base (for a same-origin deployment, `https://YOUR-RF983-HOST`). It must exactly match the website deployment's `config.js` `apiBaseUrl`, and its origin must be present in `RF983_PUBLIC_WEB_ORIGINS`. Set `RF983_PUBLIC_WEBSITE_URL` to the actual deployed website URL for ordered launch acceptance. These values are public endpoint configuration, not secrets; never put operator tokens or Icecast source credentials in browser configuration.
Keep it root-owned and readable only by the dedicated service group; this
matches the documented preflight commands run as `rf983`. Never make it
world-readable or writable, and never commit the populated file.

Configure Icecast locally and set its source password. Keep the Icecast
configuration root-owned and readable only by the required service group.
Set the source URL to a loopback endpoint, for example:

```sh
RF983_ICECAST_SOURCE_URL=icecast://source:YOUR_LOCAL_SOURCE_PASSWORD@127.0.0.1:8000/rf983.mp3
```

Use a generated URL-safe password so it does not need URL encoding. Never
commit the populated environment file or place secrets in logs, issue
comments, shell history or chat.

Install the existing hardened service units only after reviewing them on the
target OS. Enable the Icecast package service, then the RF983 control,
playout, monitor, watchdog and backup units as appropriate. Do not expose the
operator API directly to the public Internet.

## Self-hosted preflight

Run the new check as the RF983 service account after installing dependencies,
creating the persistent directories and starting Icecast:

```sh
sudo -u rf983 sh -c 'set -a; . /etc/rf983/rf983.env; set +a; python3 ops/self_hosted_preflight.py'
python3 ops/self_hosted_preflight.py --json
```

The public listener URL is read from `RF983_PUBLIC_STREAM_URL`; the legacy `STREAM_URL` name remains a fallback for older installations. An explicit `--stream-url` argument takes precedence. The check validates Python, FFmpeg, ffprobe, systemd, Icecast installation
and service state, MP3 encoder availability, loopback-only control binding,
operator-token length, private/local Icecast source configuration, playlist
configuration and persistent directory access. It never prints credentials.

A pass means local prerequisites are present. It does not prove that the
public listener is reachable, TLS is correctly configured, audio is audible,
the ISP permits inbound traffic, the server has sufficient capacity, or the
station can run continuously.

## Network and security boundary

- Keep port 8783 private; do not port-forward it.
- Expose only the reviewed public listener and TLS reverse-proxy ports.
- Configure the host firewall and router yourself; do not rely on a hosted
  edge firewall account.
- Use a TLS certificate and domain whose provisioning and renewal path has
  been reviewed. A certificate authority or domain registrar may still be an
  external dependency even when no application account is needed.
The HTTPS server in `ops/nginx-rf983.conf.example` also applies a strict
same-origin Content Security Policy, disables unused browser capabilities,
and sets same-origin opener/resource policies. The website is designed to use
same-origin assets, API and audio, with no inline scripts/styles or third-party
runtime origins. Preserve these headers when adapting the virtual host. In
particular, Nginx `add_header` directives declared inside a nested
`location` can replace inherited server-level headers; do not add nested
header directives without repeating and reviewing the complete security
header set. Validate the adapted configuration with `nginx -t` and inspect
the effective configuration before reloading Nginx.

After applying the virtual host, run the read-only effective policy audit
against the configuration Nginx actually loads:

```sh
sudo python3 /opt/rf983/Broadcast-Engine/ops/nginx_effective_security_audit.py
```

The audit invokes `nginx -T`, checks the TLS server's security headers and
public/private route boundaries, and fails if a nested location declares
`add_header` (which can replace inherited server-level headers). It does not
reload Nginx or make an HTTP request. A GO result is configuration evidence
only; still verify the deployed response headers over HTTPS from a separate
client after the operator-approved reload.

- Restrict SSH to administrator access and use key-based authentication.
- Keep source passwords, operator tokens and private keys out of Git.
- Monitor disk, CPU, memory, bandwidth, service restarts and backup results.

## Host secret and permission audit

Before enabling public services, run the read-only ownership and permissions audit as root:

```sh
sudo python3 ops/host_security_audit.py
sudo python3 ops/host_security_audit.py --json
```

It checks the root-owned `root:rf983` environment file (mode `0640`), the
operator-token placeholder/length, local Icecast source configuration, and
ownership plus exact modes of the persistent data, media, backup and log
directories. It rejects symlinked paths and never prints secret values. It
makes no changes; fix failures manually and rerun it. See
[Host secret and permission audit](HOST-SECRET-PERMISSION-AUDIT.md).

## Mandatory separate-filesystem backup gate

Before any production activation, run the strict storage acceptance command as the RF983 service account:

```sh
sudo -u rf983 python3 /opt/rf983/Broadcast-Engine/ops/storage_layout_audit.py --require-separated-backups --json
```

The state backup destination must be on a different filesystem from `/var/lib/rf983`, and the media backup destination must be on a different filesystem from the media source. A second directory, bind mount or Docker volume backed by the same filesystem is not sufficient. The check compares filesystem device IDs; it does not prove that the second filesystem is physically off-host, encrypted, independently powered, or recoverable. Those require operator-confirmed hardware topology and a successful isolated restore rehearsal. A strict-gate failure blocks production activation.

## Recovery and release evidence

The host installs a daily state-backup timer and a separate weekly media-backup timer. Media archives are written to RF983-controlled local storage and verified with per-file SHA-256 checksums. They are separate from the JSON/SQLite state bundle and are not off-host disaster recovery. See [Backup and recovery](BACKUP_RECOVERY.md) for safe verification and restore steps.

Use the local daily state-backup timer and weekly media-backup timer described
in [Backup and recovery](BACKUP_RECOVERY.md). The media archive is stored on
RF983-controlled local storage and is separate from the JSON/SQLite bundle;
it is not off-host disaster recovery.

Before launch, run the actual host acceptance, independent monitor, stream
soak, concurrent-listener test, media decode audit and public FFmpeg audio
decode probe. Evaluate all six fresh reports with
[Production release gate](PRODUCTION-RELEASE-GATE.md). Do not fabricate
evidence or mark a deployment GO from a local preflight alone.

## Current limitations

This document describes the target self-hosted topology and its checks. It
does not provision a server, configure a public DNS name, install Icecast,
configure TLS, open a firewall, or prove public audio delivery. Those steps
must be completed and tested on the RF983-controlled host.


## Icecast configuration audit

Before enabling RF983 playout, run the [local Icecast configuration audit](ICECAST-CONFIG-AUDIT.md):

```sh
sudo -u rf983 sh -c 'set -a; . /etc/rf983/rf983.env; set +a; python3 ops/icecast_config_audit.py'
python3 ops/icecast_config_audit.py --json
```

The audit checks the Icecast XML, safe file permissions, hostname, distinct
strong source/admin passwords, configured listener port, separation from
control API port 8783, the explicit Icecast `/rf983.mp3` mount, marked public within Icecast but exposed externally only through Nginx `/stream`, and that the
publisher URL uses the same mount, port and source password. It is read-only
and never prints secret values. It does not test public routing, TLS or decoded
audio; use the production release evidence runner for those live checks.

## Full media catalogue integrity before launch

After the actual catalogue database and media root have been populated, run the full read-only reconciliation gate:

```sh
sudo -u rf983 sh -c 'set -a; . /etc/rf983/rf983.env; set +a; python3 /opt/rf983/Broadcast-Engine/ops/readiness_report.py --audit-catalogue --json'
```

This verifies that catalogued tracks/news resolve to safe media paths, decodes the audio inventory, and reports duplicate files, orphan files, duration mismatches and empty playlists. Any error or incomplete audit blocks the selected readiness result. The audit never edits or deletes content. It is deliberately opt-in and bounded; tune `--catalogue-timeout` and `--catalogue-max-files` for the actual library size.

This is technical media-integrity evidence only. It does not automatically identify spoken language, prove music/news licensing, approve editorial content, or verify public listener playback.


## Public website deployment audit

After deploying the static website to the RF983-controlled Nginx document
root and configuring its public HTTPS stream/API endpoints, run:

~~~sh
sudo -u rf983 python3 /opt/rf983/Broadcast-Engine/ops/website_deployment_audit.py \
  --site-root /var/www/rf983 --json
~~~

Replace the example document root with the actual site root. The read-only
audit verifies required files, local HTML/CSS resource integrity, rejects
third-party hosted runtime assets, checks the public stream/API URL contract,
and detects credential-like keys in browser-delivered config. It does not
contact endpoints or prove DNS, TLS, CORS or live audio. A passing result is
not a substitute for the production public-stream release gate. See
[Website deployment audit](WEBSITE-DEPLOYMENT-AUDIT.md).
