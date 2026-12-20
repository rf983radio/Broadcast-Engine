# RF983 RADIO — Part 3 Cloud Readiness & Operations

Status: **Infrastructure preparation in progress; production deployment blocked.**

## Verified project baseline — 20 December 2026

### Website — RF983-Radio

- Repository: https://github.com/rf983radio/RF983-Radio
- Default branch: `main`
- Verified tree contains only `README.md`.
- No website runtime, build command, public player, stream URL or deployment artifact is present.

### Broadcast Engine

The current `main` branch contains a dependency-free Python control API, SQLite automation domain, operator CRUD and schedule/audit APIs, recurring schedule domain work, local Operator Studio, tests, backup/restore utilities and operational documentation.

The engine README explicitly states that it is **not yet a functioning audio broadcast engine**. The API health response reports `audio_pipeline=not_connected`. There is no public audio stream endpoint or website integration.

The automation planner and schedule logic are not an audio output system. Passing their tests does not establish playback.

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

- **Website:** Cloudflare Pages Free is a candidate for static website assets after a website build exists.
- **Broadcast host:** Oracle Cloud Always Free is a candidate for a Linux VM, subject to tenancy eligibility, home-region capacity and current limits.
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
| Repository recovery and baseline | Partial | Current repos inspected; website source absent |
| Unified public website | Blocked | Website main contains README only |
| Single-stream Broadcast Engine | Blocked | No audio output or public stream |
| Player/engine integration | Blocked | No public listener URL |
| Metadata and now-playing | Partial | Control API read model exists; not tied to actual playback |
| Continuous playback reliability | Not started | No audio pipeline to recover |
| Programme automation | Partial | Domain planner, recurring schedule and audit APIs exist; not connected to playback |
| Operator studio | Partial | Local Operator Studio and protected APIs exist; no full user/session identity system |
| Independent cloud deployment | Prepared only | No VM/account/region deployment |
| Monitoring and recovery | Partial | API/stream checks and backup tools; host validation pending |
| Listener/load testing | Prepared only | Smoke-test utility added; real stream absent |
| Long-duration operational verification | Blocked | No stream endpoint |
| Production-readiness review | Blocked | Acceptance gates above remain open |

## Part 3 evidence links

- Operations runbook: [ops/PART3-OPERATIONS.md](../ops/PART3-OPERATIONS.md)
- Deployment preparation: [ops/DEPLOYMENT.md](../ops/DEPLOYMENT.md)
- Backup recovery: [ops/BACKUP_RECOVERY.md](../ops/BACKUP_RECOVERY.md)
- Control API service: [ops/rf983-control.service](../ops/rf983-control.service)
- Daily backup service/timer: [ops/rf983-backup.service](../ops/rf983-backup.service), [ops/rf983-backup.timer](../ops/rf983-backup.timer)

Do not describe the radio as deployed, on-air or production-ready until the launch gates are evidenced.


## Part 3 operational tooling reconciliation

The current repository also contains the Part 3 operations kit: loopback/token/filesystem preflight, SQLite online-snapshot plus JSON integrity-checked backup bundles, verify-only and controlled restore, daily systemd backup scheduling, and a bounded single-connection stream soak utility. These tools are host-preparation and recovery controls only. They do not supply an audio pipeline, listener endpoint, media backup, cloud deployment or production evidence. See [ops/PART3-OPERATIONS.md](../ops/PART3-OPERATIONS.md) and [ops/DEPLOYMENT.md](../ops/DEPLOYMENT.md).
