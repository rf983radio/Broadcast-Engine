# RF983 RADIO — Self-hosted infrastructure blueprint

## Non-negotiable operating rule

RF983 RADIO must run on servers and cloud infrastructure directly controlled by the RF983 team. No third-party hosted radio platform, streaming relay, website builder, hosted database, monitoring SaaS, automation service, analytics service or external webhook may be required for normal operation. Do not create new third-party service accounts as a prerequisite for deployment.

This is an infrastructure rule, not a ban on open-source software. Install and operate Linux, Nginx, Icecast, Python and FFmpeg on RF983-controlled machines. Package repositories may be used during installation and maintenance; they must not become runtime service dependencies.

GitHub remains the existing source-code collaboration location. It is not part of the live broadcast path. A production host should be deployable from a pinned source release or locally held source mirror, without calling GitHub at runtime.

## Target topology

A single Linux host is the first deployable topology. Split roles across RF983-controlled machines only when measured capacity or isolation requirements justify it.

Listeners → RF983-controlled public IP + Nginx → local website files, local RF983 API and local Icecast listener mount. The scheduler and local media library feed the FFmpeg playout publisher, which publishes to local Icecast. SQLite, state, audit, backups and monitoring remain on persistent RF983-controlled storage.

### Services and boundaries

| Service | Responsibility | Exposure |
|---|---|---|
| Nginx | TLS termination, static website, public reverse proxy | Public 80/443 |
| Icecast | Listener stream mount | Loopback only; Nginx proxies the listener mount |
| RF983 control API | Public read-only status/feed and private operator API | Loopback only |
| RF983 playout | Scheduler + persistent FFmpeg source publisher | No public listener port |
| Watchdog / monitor | Independent listener decode and host health checks | Local services only |
| SQLite + media | Catalogue, schedules, state and owned/licensed media | Local persistent storage |
| Backup timer | Integrity-checked local backup bundles | Local filesystem |

Keep the Icecast admin interface and source port inaccessible from the public network. The public listener route must expose only the intended mount. Keep /operator and /api/v2/* off the public reverse proxy until a separately reviewed operator authentication/session and TLS access design exists. The current shared bearer-token API is not a browser session system.

## No-new-account policy

The following are not allowed as runtime requirements:

- Hosted radio/streaming providers or third-party relays.
- Cloudflare, hosted static-site platforms, hosted tunnels or CDN services.
- Hosted databases, object storage, backup SaaS or monitoring dashboards.
- Third-party uptime monitors, analytics beacons, webhooks or push notification providers.
- External font, script, player, image or CSS CDNs in the public website.

The following are compatible with this policy:

- An RF983-owned server or cloud VM, with firewall and operating-system access controlled by RF983.
- Open-source software installed and operated on that server.
- Local DNS resolver/cache, local monitoring, local backups and local alert logs.
- A domain and public IP already controlled by RF983.

A public domain name still requires control of its DNS records, and public HTTPS requires a certificate trusted by listeners' browsers. If RF983 already controls a domain, point its DNS directly at the RF983 public IP. Do not put a third-party proxy/CDN in front of it. Certificate issuance may involve a certificate authority; this is a browser trust dependency, not a hosted application or radio service. If the project has no domain yet, do not silently create an account with a registrar: record domain/TLS as a launch prerequisite and agree the ownership route first.

## Host and network requirements

- Linux host with persistent disk, systemd, Python 3.10+ (3.11+ recommended), FFmpeg/ffprobe, Icecast and Nginx.
- Static website files served from a local directory such as /var/www/rf983.
- RF983 API bound to 127.0.0.1:8783.
- Icecast listener/source/admin interfaces bound to loopback where the selected Icecast build supports it; never publish its admin interface.
- Nginx is the only public HTTP(S) entry point. Open only the required public ports.
- Persistent media, SQLite, state and backups stored outside the source checkout.
- Source credentials, TLS private keys and operator secrets stored in root-owned protected files, never in Git.
- Time synchronisation and host firewall enabled; no external service callback required for normal operation.

The example reverse-proxy layout is in ops/nginx-rf983.conf.example. Replace its example hostname and certificate paths before use. It is a template, not a production-ready security approval.

## Deployment sequence

1. Provision a host that RF983 controls. Confirm actual CPU, RAM, disk, bandwidth, egress limits and recurring cost before selecting it. A free-tier label is not a guarantee of capacity or permanent availability.
2. Install and pin the operating-system packages for Nginx, Icecast, Python and FFmpeg. Record versions in the deployment inventory.
3. Create the dedicated rf983 service account and persistent directories described in the operations runbook.
4. Configure Icecast with unique source, relay and administrator credentials. Bind internal interfaces privately and test the local mount before exposing Nginx.
5. Configure the playout source URL to reach the local Icecast mount. Keep credentials in the protected environment file.
6. Install and enable the control, playout, monitor, watchdog and backup systemd units appropriate to the deployed release.
7. Install the website files locally and configure Nginx to serve them and proxy only the public API and listener mount.
8. Configure the exact public origin in RF983_PUBLIC_WEB_ORIGINS. Same-origin hosting is preferred and avoids a separate browser CORS dependency.
9. Run deployment preflight, media audit, local Icecast acceptance, independent listener decode, backup/restore and reboot tests.
10. Keep the public launch blocked until the production release gate has fresh decoded-audio evidence from the real public listener.

## Operational independence checks

Before release, verify all of the following from the host:

- With outbound connections to non-essential service providers blocked, the website, API, scheduler, playout, stream and operator functions continue to work.
- No page loads fonts, scripts, stylesheets, images, analytics or player code from third-party origins.
- No runtime component calls a hosted database, cloud storage, CDN, tunnel, alerting or monitoring endpoint.
- Icecast source/admin ports and the RF983 operator API are not reachable from the public network.
- The public listener URL resolves directly to RF983-controlled infrastructure and independent FFmpeg decoding succeeds.
- Reboot and service restart recover the local stack without manual login.
- Local backups can be verified and restored; media is included in a separately tested backup plan.
- No secret, credential-bearing URL, private key or populated environment file is present in Git or public responses.

## Current limits

This blueprint does not provision a server, acquire a domain, issue a trusted certificate, configure a firewall, create Icecast credentials or prove that the public stream works. It defines a self-hosted deployment target. Actual readiness must be demonstrated on the selected RF983-controlled host using the production release gate.
