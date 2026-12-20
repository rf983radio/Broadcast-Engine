# RF983 RADIO — Part 3 Cloud Readiness & Operations

Status: **Infrastructure preparation in progress; production deployment blocked.**

## Verified project baseline — 20 December 2026

### Website — RF983-Radio

- Repository: https://github.com/rf983radio/RF983-Radio
- Default branch: `main`
- The repository now contains the public website source, responsive listener player, reconnect handling, truthful ON AIR / STREAM UNVERIFIED states, installable PWA assets and self-hosting checks.
- The website is a separate repository from the Broadcast Engine.
- A configured production stream URL and successful playback against the real RF983 host still require deployment-time verification.

### Broadcast Engine

The current `main` branch contains the Python control API, SQLite automation domain, continuous playout supervisor, Icecast publisher integration, programme/news scheduling, recurring schedule domain, Operator Studio, watchdogs, backup/restore tools and operational acceptance utilities.

The engine source includes a continuous playout implementation, but repository code and automated tests do not prove that a real RF983 host is configured, that an Icecast listener is reachable, or that listeners can hear continuous audio. The production stream and host deployment remain unverified.

The automation planner and schedule logic supply decisions to playout; passing their tests alone does not establish real-world playback.

## Branch reconciliation

- `main` is the current authoritative baseline.
- Older Part 1 and Part 3 branches were behind main at the last comparison and must not be used as deployment bases without reconciliation.
- `part-3-resilience-backup-v2` contains backup and restore work now present on main. This branch builds on the main versions rather than duplicating them.
- The active development branch for this milestone is `part-3-ops-expansion`.

## Part 3 implementation in this branch

1. **Persistent data contract:** explicit paths for JSON state, SQLite automation DB, media root and backup directory.
2. **Fail-closed preflight:** validates loopback-only API binding, port range, token presence/length without printing it, CORS origin shape and persistent path access.
3. **Startup gate:** systemd runs preflight before starting the control API.
4. **Backup verification hardening:** restore validates exact archive members, member sizes, manifest structure, SHA-256 hashes, JSON shape and SQLite integrity before staging replacement files; supports verify-only mode.
5. **Scheduled backup:** systemd oneshot service plus daily persistent timer, with 14-bundle retention.
6. **Stream soak test:** one continuous HTTP connection, bounded duration, byte count and average transfer-rate report.
7. **Concurrent-listener smoke test:** bounded parallel connection probes with response latency and byte-delivery metrics.
8. **Automated CI:** engine and operations tests across Python 3.10–3.13 on this branch and pull requests.

## Operational caveats

- Backup bundles include JSON state and the SQLite catalogue only. They do not include media files or off-host storage.
- Restore replaces two files individually, not as one cross-file transaction. Stop the service and verify after restore.
- The preflight checks configuration and filesystem access, not token entropy or complete API security.
- The soak and listener tools check byte delivery only; they do not decode audio, verify metadata or certify capacity.
- The systemd units have not yet been installed on a real VM.
- No cloud resources have been provisioned and no live deployment has been performed.

## Zero-budget candidate topology

- **Website:** deploy the static website to RF983-controlled hosting. GitHub Pages, Cloudflare Pages and other externally hosted website platforms are not approved under the RF983 infrastructure-only objective unless explicitly authorised.
- **Broadcast host:** use an RF983-controlled server/cloud environment selected by the project owner. No provider account, VM or paid resource is approved or provisioned.
- **Audio:** exactly one public listener endpoint and one audio pipeline, once implemented and verified.
- **Operator API:** localhost-bound service behind a reviewed TLS/operator access design.
- **Monitoring:** host service checks, stream byte/decoder checks, backup verification, resource and egress monitoring.

No provider is approved or guaranteed. Do not use trial credits, paid resources or an upgrade to work around capacity. A real account and region check is required before provisioning.

## Launch gates

Production launch remains blocked until:
1. Website source and responsive player are present and tested.
2. One real audio pipeline and one public listener URL exist.
3. Metadata reflects actual playback.
4. The engine and website integrate using the same single stream.
5. Operator access is hardened beyond the prototype shared bearer token.
6. The backup timer and restore are tested on the target host.
7. Actual audio decoding, sustained playback and restart recovery pass.
8. Concurrent listener/load testing is completed with measured resource and egress use.
9. Media storage and rights-aware backup are addressed.
10. Free-tier eligibility, region availability, bandwidth and resource limits are verified.

## Current milestone status

| Milestone | Status | Evidence / remaining work |
|---|---|---|
| Repository recovery and baseline | In progress | Both repositories contain active source and automated checks |
| Unified public website | Implemented in source | Responsive listener website and installable PWA; production hosting still requires RF983-controlled deployment |
| Single-stream Broadcast Engine | Implemented in source; host unverified | Continuous playout/publisher code exists; real listener path needs host verification |
| Player/engine integration | Partially implemented | Website player and public status contract exist; production URL and end-to-end playback require verification |
| Metadata and now-playing | Partially implemented | API and playout metadata code exist; live host correctness remains unverified |
| Continuous playback reliability | Partially implemented | Supervisor, watchdog and silence checks exist; sustained real-host testing remains |
| Programme automation | Partially implemented | Schedule and recurring domain logic exists; actual playout execution must be verified on host |
| Operator studio | Implemented in source; security hardening outstanding | Local Studio and protected APIs exist; production identity/session/TLS review remains |
| Independent cloud deployment | Not deployed | No RF983-controlled production host has been provisioned or verified |
| Monitoring and recovery | Tooling implemented; host validation pending | Watchdogs, backup checks and recovery drills exist; real-host rehearsals remain |
| Listener/load testing | Tooling prepared; production results absent | Smoke tests are not capacity certification |
| Long-duration operational verification | Not yet evidenced | 24-hour decode tooling exists; no real RF983 run result is available |
| Production-readiness review | Blocked | Real deployment, security, stream, backup and recovery gates remain open |

## Part 3 evidence links

- Operations runbook: [ops/PART3-OPERATIONS.md](../ops/PART3-OPERATIONS.md)
- Deployment preparation: [ops/DEPLOYMENT.md](../ops/DEPLOYMENT.md)
- Backup recovery: [ops/BACKUP_RECOVERY.md](../ops/BACKUP_RECOVERY.md)
- Control API service: [ops/rf983-control.service](../ops/rf983-control.service)
- Daily backup service/timer: [ops/rf983-backup.service](../ops/rf983-backup.service), [ops/rf983-backup.timer](../ops/rf983-backup.timer)

Do not describe the radio as deployed, on-air or production-ready until the launch gates are evidenced.


## Part 3 operational tooling reconciliation

The current repository also contains the Part 3 operations kit: loopback/token/filesystem preflight, SQLite online-snapshot plus JSON integrity-checked backup bundles, verify-only and controlled restore, daily systemd backup scheduling, and a bounded single-connection stream soak utility. These tools are host-preparation and recovery controls only. They do not supply an audio pipeline, listener endpoint, media backup, cloud deployment or production evidence. See [ops/PART3-OPERATIONS.md](../ops/PART3-OPERATIONS.md) and [ops/DEPLOYMENT.md](../ops/DEPLOYMENT.md).
