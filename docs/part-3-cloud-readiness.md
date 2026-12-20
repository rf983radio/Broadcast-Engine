# RF983 RADIO — Part 3 Cloud Readiness & Operations

Status: **Infrastructure preparation in progress; production deployment blocked.**

## Verified project baseline — 20 December 2026

### Website — RF983-Radio

- Repository: https://github.com/rf983radio/RF983-Radio
- Default branch: `main`
- Verified tree contains only `README.md`.
- No website runtime, build command, public player, stream URL or deployment artifact is present.

### Broadcast Engine

The current `main` branch contains a dependency-free Python control API, a separate SQLite automation domain, API adapters, tests, operational utilities and deployment documentation.

The engine README explicitly states that it is **not yet a functioning audio broadcast engine**. The API health response reports `audio_pipeline=not_connected`. There is no public audio stream endpoint or website integration.

The automation planner and schedule logic are not an audio output system. Passing their tests does not establish playback.

## Branch reconciliation

- `main` is the current authoritative baseline.
- `part-1-foundation`, `part-3-cloud-readiness` and `part-3-ops-foundation` are behind the current `main` and should not be used as deployment bases without reconciliation.
- `part-3-resilience-backup-v2` contains unique integrity-checked backup and restore work. This Part 3 branch ports that work onto the current baseline and adds tests, a verify-only restore mode, and operational scheduling. The older branch remains unmerged and is not the deployment base.
- This branch is `part-3-mega-operations`; it is isolated from `main` pending CI and review.

## Part 3 implementation in this branch

1. **Persistent data contract:** explicit paths for JSON state, SQLite automation DB, media root and backup directory under documented locations.
2. **Preflight validation:** verifies loopback-only API binding, port range, token length/placeholder rejection, CORS origin shape and filesystem permissions without printing secrets.
3. **Integrity-checked backups:** snapshots SQLite using its online backup API, packages it with JSON state, and writes a SHA-256 manifest.
4. **Restore safety:** verifies archive members, sizes, hashes, JSON shape and SQLite integrity before staging replacement files; supports verify-only mode.
5. **Scheduled backup:** systemd oneshot service plus daily persistent timer, with a 14-bundle retention default.
6. **Stream soak test:** one continuous HTTP connection, bounded duration, byte count and average bitrate report.
7. **Automated CI:** engine and operations tests across Python 3.10–3.13 on the Part 3 branch and pull requests.

## Operational caveats

- Backup bundles include JSON state and the SQLite catalogue only. They do not include media files or off-host storage.
- Restore replaces two files individually, not as one cross-file transaction. Stop the service and verify after restore.
- The preflight checks configuration and filesystem access, not token entropy or complete API security.
- The soak test checks byte continuity only; it does not decode audio, verify metadata or test concurrent listeners.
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
| Programme automation | Partial | Domain planner and schedule APIs exist; not connected to playback |
| Operator studio | Partial | Protected API exists; no complete studio/session/role system |
| Independent cloud deployment | Prepared only | No VM/account/region deployment |
| Monitoring and recovery | Partial | API/stream checks and backup tools; host validation pending |
| Listener/load testing | Blocked | No stream endpoint |
| Long-duration operational verification | Blocked | No stream endpoint |
| Production-readiness review | Blocked | Acceptance gates above remain open |

## Part 3 evidence links

- Operations runbook: [ops/PART3-OPERATIONS.md](../ops/PART3-OPERATIONS.md)
- Deployment preparation: [ops/DEPLOYMENT.md](../ops/DEPLOYMENT.md)
- Control API service: [ops/rf983-control.service](../ops/rf983-control.service)
- Daily backup service/timer: [ops/rf983-backup.service](../ops/rf983-backup.service), [ops/rf983-backup.timer](../ops/rf983-backup.timer)

Do not describe the radio as deployed, on-air or production-ready until the launch gates are evidenced.
