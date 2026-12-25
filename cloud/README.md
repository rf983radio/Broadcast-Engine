# RF983 CLOUD — self-hosted foundation

Nextcloud is the initial open-source file platform. RF983-owned software provides the branded console, policy boundaries and future API/MCP adapters.

## Included foundation
- Docker Compose baseline: Nextcloud, MariaDB and Redis.
- Persistent volumes for database, files/configuration and Redis.
- Nextcloud published only on host loopback (default 127.0.0.1:8088); an RF983-managed reverse proxy must provide HTTPS.
- Responsive RF983 CLOUD console shell with truthful unconfigured states.
- Windows + WSL2 development guidance; production targets an always-on RF983-controlled Linux host.

This is not a production deployment. No host, disk, account, public endpoint, TLS certificate or live Nextcloud instance is provisioned.

## Architecture

```text
Browser / optional compatible ChatGPT MCP client
          | HTTPS
RF983 branded console       Nextcloud web + WebDAV
          |                          |
RF983 Control API / MCP Gateway (future, allowlisted)
          |                          |
       Nextcloud adapter -------------+
          |
RF983 audit / policy / health layer (future)
          |
RF983-controlled Linux host
  Docker + Nextcloud + MariaDB + Redis + persistent storage
```

The console and future MCP tools must use the same RF983 authorization layer. Never expose arbitrary shell, Docker socket, database credentials, app passwords or raw file contents through MCP. Begin with read-only health and aggregate storage summaries. Mutations require user-scoped authorization, audit events, CSRF protection and explicit confirmation.

## ₹0 and ownership policy
- No paid hosting, managed database, hosted object storage, CDN, tunnel, SaaS identity, analytics or external backup is required or approved.
- Docker, Nextcloud, MariaDB and Redis are software; they do not supply compute, disks, power, internet access or bandwidth.
- Production machine and primary storage must be owned or directly administered by RF983 and remain online independently of the Windows PC.
- ₹0 is not guaranteed by software. Existing RF983-controlled resources must supply hardware, power and connectivity. Do not provision paid/trial resources without approval.

## Windows development
1. Use WSL2 and Docker Desktop only if available/approved.
2. Clone inside the WSL2 Linux filesystem.
3. Copy `.env.example` to `.env`; generate unique local secrets. Never commit `.env`.
4. Set reviewed immutable `tag@sha256:` image references in `.env` for MariaDB, Redis and Nextcloud (the same Nextcloud reference is used for web and cron).
5. Run `python3 cloud/ops/compose_image_pin_audit.py --env-file cloud/.env`.
6. Run `docker compose --env-file cloud/.env -f cloud/compose.yaml config --quiet`.
7. Start with `docker compose --env-file cloud/.env -f cloud/compose.yaml up -d`.
8. Open `http://127.0.0.1:8088` and complete Nextcloud setup locally.
9. Stop with `docker compose --env-file cloud/.env -f cloud/compose.yaml down`. Do not use `down -v` unless intentionally destroying local data.

Local services stop when Windows/Docker Desktop stops. This is not production hosting.

## Linux production preparation
- Install the reviewed boot-time Compose unit from `cloud/systemd/rf983-cloud-compose.service` only after the host and protected `cloud/.env` file are prepared; follow the explicit activation steps in [deployment checklist](DEPLOYMENT.md).
- Confirm RF983-controlled always-on Linux host, disk/RAM/CPU/network capacity.
- Put host behind reviewed Nginx HTTPS reverse proxy; keep Nextcloud bound to loopback.
- Configure trusted domains and proxy/overwrite settings only after actual hostname/TLS exists.
- Configure persistent storage and a separate backup destination. Docker volumes alone are not backups.
- Configure cron background jobs, update policy, upload limits, monitoring and restore drills.
- Validate TLS, WebDAV, upload/download, permissions, database integrity, backup restore and file hashes on the real host.
- Never store secrets in Git, console JavaScript, screenshots, issues or CI logs.

## Current limitations / next gates
1. RF983 Control API and authenticated identity/session adapter are not implemented.
2. Nextcloud provides users/groups/quotas/sharing/WebDAV; RF983 SSO and unified policy are not integrated.
3. Branded console is a truthful launch/status shell, not yet a complete file manager or admin backend.
4. Storage metrics, backup scheduler, off-host backup and restore automation require real host/storage targets.
5. Sync, resumable uploads, integrity reconciliation and audit aggregation require implementation and tests.
6. MCP Gateway is not implemented or connected to ChatGPT.
7. No production deployment, storage, public URL, uptime or ₹0 operating cost is claimed.

See [deployment checklist](DEPLOYMENT.md) and [security model](SECURITY.md).


## Release readiness

See [RELEASE-GATE.md](RELEASE-GATE.md) for the 26 December 2026 launch checklist and run `python3 cloud/ops/release_readiness.py --help` for the point-in-time host diagnostics. The checks intentionally fail closed when public HTTPS or backup evidence is missing.


## Control API

The opt-in, read-only RF983 Control API now has its own [security and operations guide](CONTROL-API.md).
It is not enabled by Compose and is not yet connected to the browser console, Nextcloud identity
or MCP. Keep it loopback-only and review its service account, audit directory and reverse-proxy
allowlist before any host activation.


Production and local Compose use digest-pinned images. The `.env.example` intentionally leaves image references empty; fill them with reviewed upstream tag-plus-SHA-256 manifest references before Compose configuration or startup. See [deployment checklist](DEPLOYMENT.md).
