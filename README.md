# RF983 RADIO — Broadcast Engine

## Project direction

RF983 RADIO is being built as an independent online radio station. The public website, API, Icecast listener, continuous playout, monitoring and storage are intended to run on infrastructure controlled by RF983. The live station must not depend on a third-party hosted radio platform, CDN, tunnel, database, backup, analytics or monitoring service.

The engine includes a dependency-free Python control API, SQLite automation domain and FFmpeg/Icecast continuous playout runtime. It can publish when a real Icecast source, valid media library and host configuration are supplied. This repository does not provision the host, Icecast instance, credentials, public IP, domain or TLS certificate.

## Implemented

- Dependency-free Python HTTP control API with health and now-playing read endpoints.
- Operator-token protected v2 automation routes with bounded per-peer request throttling.
- SQLite catalogue for tracks, ordered playlists, programmes, Malayalam news, playback history and operator audit events.
- Media path validation against traversal, missing/empty files and unsupported extensions.
- Optional FFprobe-backed media integrity preflight with bounded per-file timeouts, audio-stream checks and sanitized reports.
- Multilingual playlist metadata and recent-track cooldown rotation.
- Malayalam-only news scheduling and news-over-programme priority.
- Schedule-aware playout that checks for due Malayalam news during active media and preempts it without reconnecting the persistent Icecast encoder.
- One-off timezone-aware programme windows and playlist selection.
- Weekly recurring programme rules with local timezone, effective dates and overnight windows.
- Bounded recurring occurrence expansion, overlap reports and recurring playlist selection in the next-play planner.
- Schedule reports with overlapping-programme warnings.
- Validated create, update and delete operations for tracks, playlists, programmes and news.
- Audit feed for operator mutations; deleting a playlist referenced by a programme is rejected.
- Responsive local Operator Studio at /operator, with catalogue, playlist, one-off programme, recurring programme and Malayalam-news controls, schedule conflict reports and audit history.
- Dry-run next-play preview and media-library validation.
- Integrity-checked JSON/SQLite backup and restore utilities.
- Continuous playout publisher recovery with bounded exponential backoff, success reset and credential-free failure codes.
- PCM RMS and peak-level telemetry, sustained-silence detection and clipping warnings integrated with health and incident history.
- Authenticated on-demand public stream probe for HTTP delivery and MP3/Ogg framing.
- Current track, artist, language and programme metadata in runtime status and a public read-only now-playing API.
- Public listener verification reported separately from local playout; the website can distinguish engine-active from independently decoded listener audio.
- Optional dynamic Icecast listener metadata updates at item transitions.

## Public website integration

See [Public live status API](docs/public-live-status-api.md) for the exact-origin CORS allowlist. Only unauthenticated public live-status and public-feed GET routes are browser-readable; operator routes remain outside browser CORS. Set RF983_PUBLIC_WEB_ORIGINS to the actual deployed website origin(s). This is configuration, not proof that a public website or stream has been deployed.

## Self-hosted infrastructure policy

RF983 RADIO is designed for servers RF983 owns or directly administers. The target stack uses host-installed Linux/systemd, FFmpeg, Icecast and local SQLite; it must not depend on managed radio, database, monitoring or cloud-platform accounts. See [Self-hosted deployment](ops/SELF-HOSTED-DEPLOYMENT.md), the [Nginx public-edge example](ops/nginx-rf983.conf.example), and run python3 ops/self_hosted_preflight.py on the configured host. This local check is not proof of public reachability or zero-cost hosting.

## Run the control API locally

Python 3.11+ is recommended. No third-party Python packages are required.

```sh
export RF983_OPERATOR_TOKEN='replace-with-a-long-random-secret'
export RF983_HOST='127.0.0.1'
export RF983_PORT='8783'
python engine/server.py
```

All operator routes require Authorization: Bearer <token>. Keep the service bound to localhost until a properly secured deployment/reverse-proxy design is completed. Never commit the token.

## Operator API protection

See [Operator API protection](docs/operator-api-protection.md) for the process-local request rate limit, strict JSON request-body validation and security response headers. This is an additional guardrail, not a substitute for HTTPS, a trusted reverse proxy, firewall rules or external edge rate limiting.

## Automation core

See [Part 2 Automation Core](docs/part-2-automation-core.md).

Start the server and open http://127.0.0.1:8783/operator for the local Operator Studio. The automation API is a control and planning layer. Its preview endpoint returns a decision; it does not start playback or write playback history. The operator audit feed records resource mutations and changed field names, not credentials or submitted field values.

## Operations and release gate

See [Part 3 Operations Runbook](ops/PART3-OPERATIONS.md) for persistent data paths, fail-closed deployment preflight, hardened systemd startup, scheduled integrity-checked backups, verify-only restore, stream soak testing and bounded concurrent-listener smoke tests.

See [Production Release Gate](ops/PRODUCTION-RELEASE-GATE.md) for the evidence required before a production GO decision. A passing control API check or unit-test suite is not proof of live audio. The final gate requires fresh independent FFmpeg audio-decode evidence from the actual public listener, alongside host, monitor, media, backup and listener checks.

Backup bundles currently include JSON state and an SQLite online snapshot, not the media library or off-host disaster recovery. Media needs a separately approved, rights-aware backup plan on RF983-controlled storage.

## Tests

```sh
python -m compileall -q engine ops
python -m unittest discover -s engine/tests -v
python -m unittest discover -s ops/tests -v
```

GitHub Actions runs engine and operations tests on Python 3.10–3.13.

## Known limitations and remaining work

- The playout runtime still requires real-host Icecast configuration and independent listener validation. No public listener endpoint or website deployment is configured in this repository.
- Live website-to-engine integration still depends on deployed API/stream URLs, exact-origin configuration and target-host validation.
- Scheduled programme playlist changes take effect at media-item boundaries; due Malayalam news can preempt active media within the bounded schedule polling interval. Exact timing and target-host behaviour still require live validation.
- Schedule conflict reports are advisory; operators must resolve overlapping programmes.
- The optional FFprobe preflight validates audio-stream structure when installed, but the normal catalogue still performs filesystem checks only. It does not prove that content is the intended language or that the file will play correctly through the live encoder.
- No crossfade, loudness normalization, operator pause/resume controls or distributed single-publisher enforcement. Operator skip is available, but still needs real-host workflow validation. Dynamic Icecast metadata requires host-configured admin credentials and validation against the actual server.
- PCM silence and clipping monitoring are local decoded-PCM diagnostics; they do not normalise gain or repair clipped source audio. Publisher restart backoff is process-local and still needs real-host failure testing.
- News language is an operator-supplied ml label; audio-language verification is not implemented.
- SQLite is intended for one local engine process; multi-process concurrency and backup/restore need operational testing.
- The API uses a shared bearer token, not a full session system. HTTPS, secret rotation, browser-session protections and security review are required before network exposure. The built-in operator rate limiter is process-local; configure equivalent limits at the reverse proxy.
- Backup bundles do not include media files or off-host recovery.
- The stream probe checks a bounded sample for HTTP delivery and basic container framing; it does not decode audio or certify capacity. The operations soak and listener tools check byte delivery only.
- systemd units, timer behaviour, backup restore, Nginx configuration and stream tests still require validation on the actual target host.

Passing domain/API/operations tests is not proof of an actual Icecast handshake, listener audio, gapless transitions or 24/7 reliability. Cloud deployment and production launch remain gated by target-host validation and website integration.
