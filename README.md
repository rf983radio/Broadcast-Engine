# RF983 RADIO — Broadcast Engine

## Infrastructure independence — non-negotiable

RF983 RADIO's runtime must use only servers and infrastructure owned or directly controlled by RF983. Do not add hosted radio platforms, streaming relays, CDN or tunnel services, hosted databases or storage, SaaS monitoring, analytics, external webhooks or managed authentication. The station must continue operating without GitHub or any source-code hosting service being reachable. Open-source software installed and operated on our own host is allowed.

See [Self-hosted infrastructure blueprint](docs/self-hosted-infrastructure.md), [Self-hosted deployment](ops/SELF-HOSTED-DEPLOYMENT.md), [Linux deployment guide](ops/DEPLOYMENT.md) and [Host bootstrap](ops/HOST-BOOTSTRAP.md). Nginx configuration is an example only and requires host-specific security review.

## Part 5 content and broadcasting governance

Part 5 specifications:
- [Music, Malayalam news and broadcasting operations](docs/part5-content-governance.md)
- [Part 5 ↔ Part 4 ↔ Part 6 integration contract](docs/part5-part4-part6-contract.md)
- [Part 5 test plan and launch gates](docs/part5-test-plan.md)
- [Daily broadcast operations record](docs/part5-daily-operations-template.md)
- [Content governance engine and runtime integration](docs/part5-content-governance-engine.md)
- [Malayalam news candidate source register](docs/part5-news-source-register.md)
- [Practical Malayalam newsroom workflow](docs/part5-malayalam-newsroom-workflow.md)
- [Structured Malayalam news intake JSON Schema](ops/schemas/malayalam-news-intake.schema.json)
- [Rights and news expiry watch](docs/part5-expiry-watch.md)
- [Consolidated Part 5 launch readiness gate](docs/part5-launch-readiness.md)
- [Rights and news expiry watch](docs/part5-expiry-watch.md)

The Part 5 SQLite content registry supports quarantine, SHA-256 integrity, granular rights/use/territory checks, Malayalam script lint, source evidence, duplicate detection, editorial/audio review and correction/withdrawal. Part 4 has an optional per-decision gate controlled by `RF983_REQUIRE_CONTENT_GOVERNANCE=1`, checked before decoder handoff. For production, enable it alongside the existing station-wide `RF983_REQUIRE_MEDIA_RIGHTS=1` gate and independently review/populate both registries. Existing catalogue entries are not automatically approved.

Use `ops/content_governance_admin.py` for local asset, rights and Malayalam-news records.

Run the consolidated Part 5 launch readiness check on the RF983-controlled host before release assessment:

```sh
python3 ops/part5_launch_readiness.py \\
  --database /var/lib/rf983/automation.sqlite3 \\
  --media-root /var/lib/rf983/media \\
  --rights-registry /etc/rf983/media-rights.json \\
  --territory IN --within-days 14
```
A passing Part 5 report is not whole-project launch approval and never starts playout.

Run the read-only rights/news expiry watch before daily schedule publication:

```sh
python3 ops/content_governance_expiry_report.py \
  --database /var/lib/rf983/automation.sqlite3 \
  --within-days 14
```
 Run the release audit against the live automation database and media root:

```sh
python3 ops/content_governance_preflight.py \
  --database /var/lib/rf983/automation.sqlite3 \
  --media-root /var/lib/rf983/media \
  --territory IN
```

Official news domains in the source register are candidate research channels only; no reuse or broadcast permission is claimed. Unicode checks do not prove Malayalam meaning or spoken language; human editorial and audio review remain mandatory. Documentation and tests do not constitute launch approval. Do not start live broadcasting until all Parts 1–6 release gates and target-host/listener checks pass.

### Part 5.5 daily operations control

Run the read-only daily Part 5 and schedule audit on the RF983-controlled host. It checks runtime governance/rights readiness, expiry findings, enabled programme timestamps/timezones, overlap warnings and scheduled Malayalam-news media paths. It writes a private JSON report and never authorises or starts playout. See [Part 5.5 Daily Operations Control](docs/part5-daily-operations-control.md).

```sh
python3 ops/daily_operations_report.py \
  --database /var/lib/rf983/automation.sqlite3 \
  --media-root /var/lib/rf983/media \
  --rights-registry /etc/rf983/media-rights.json \
  --territory IN --within-days 14 \
  --report /var/lib/rf983/reports/daily-operations.json
```

A passing report is not whole-project launch approval or proof of public listener audio. Programme overlaps remain operator-review warnings, and Malayalam editorial/audio approval remains human-controlled.

## Part 2 development status

The repository contains a dependency-free operator control API, SQLite automation domain and an FFmpeg/Icecast continuous playout runtime. The runtime can publish when a real Icecast source and valid media library are configured; this repository does not provision the Icecast server, credentials, cloud host or public listener endpoint.

## Implemented

- Dependency-free Python HTTP control API with health and now-playing read endpoints.
- Operator-token protected v2 automation routes with bounded per-peer request throttling.
- SQLite catalogue for tracks, ordered playlists, programmes, Malayalam news, playback history and operator audit events.
- Media path validation against traversal, missing/empty files and unsupported extensions.
- Optional FFprobe-backed media integrity preflight with bounded per-file timeouts, audio-stream checks and sanitized reports.
- Multilingual playlist metadata and recent-track cooldown rotation.
- Optional continuity playlist failover when the active/default playlist has no tracks; scheduled Malayalam news and populated programme playlists retain priority.
- Malayalam-only news scheduling and news-over-programme priority.
- Schedule-aware playout that checks for due Malayalam news during active media, preempts an intro when news becomes due, and defers news until the natural end of any active music/fallback/programme item without reconnecting the persistent Icecast encoder.
- One-off timezone-aware programme windows and playlist selection.
- Weekly recurring programme rules with local timezone, effective dates and overnight windows.
- Bounded recurring occurrence expansion, overlap reports and recurring playlist selection in the next-play planner.
- Schedule reports with overlapping-programme warnings.
- Validated create, update and delete operations for tracks, playlists, programmes and news.
- Audit feed for operator mutations; deleting a playlist referenced by a programme is rejected.
- Responsive local Operator Studio at `/operator`, with catalogue, playlist, one-off programme, recurring programme and Malayalam-news controls, schedule conflict reports and audit history.
- Dry-run next-play preview and media-library validation.
- Integrity-checked JSON/SQLite backup and restore utilities.
- Continuous playout publisher recovery with bounded exponential backoff, success reset and credential-free failure codes.
- PCM RMS and peak-level telemetry, sustained-silence detection and clipping warnings integrated with health and incident history.
- Authenticated on-demand public stream probe for HTTP delivery and MP3/Ogg framing.
- Current track, artist, language and programme metadata in runtime status and a public read-only now-playing API.
- Public listener verification is reported separately from local playout; the website can distinguish engine-active from independently decoded listener audio.
- Optional dynamic Icecast listener metadata updates at item transitions.

## Privacy-first listener intelligence

See [Privacy-first listener intelligence](docs/listener-intelligence.md). The local collector reads only the aggregate listener count for the configured Icecast mount, persists timestamp/count pairs in a local SQLite database, enforces bounded retention, and exposes an operator-authenticated summary API at `/api/v2/listeners/summary`. It does not store listener IP addresses, identities, user agents, cookies, referrers or per-listener histories. The collector is opt-in and requires a loopback-only Icecast stats endpoint; no third-party analytics or hosted service is used.

## Public website integration

See [Public live status API](docs/public-live-status-api.md) for the exact-origin CORS allowlist. Only the unauthenticated public live-status and public-feed GET routes are browser-readable; operator routes remain outside browser CORS. Set `RF983_PUBLIC_WEB_ORIGINS` to the actual deployed website origins. This does not configure a public stream URL or deploy the website/API.

## Run the control API locally

Python 3.11+ is recommended. No third-party packages are required.

```sh
export RF983_OPERATOR_TOKEN='replace-with-a-long-random-secret'
export RF983_HOST='127.0.0.1'
export RF983_PORT='8783'
python engine/server.py
```

All operator routes require `Authorization: Bearer <token>`. Keep the service bound to localhost until a properly secured deployment/reverse-proxy design is completed. Never commit the token.

## Operator API protection

See [Operator API protection](docs/operator-api-protection.md) for the process-local request rate limit, strict JSON request-body validation and security response headers. This is an additional guardrail, not a substitute for HTTPS, a trusted reverse proxy, firewall rules or equivalent request limits in the self-hosted Nginx reverse proxy.

## Automation core

See [Part 2 Automation Core](docs/part-2-automation-core.md).

Start the server and open `http://127.0.0.1:8783/operator` for the local Operator Studio. The automation API is a control and planning layer. Its preview endpoint returns a decision; it does not start playback or write playback history. The operator audit feed records resource mutations and changed field names, not credentials or submitted field values.

## Self-hosted infrastructure policy

RF983 RADIO is designed for servers RF983 owns or directly administers. The target stack uses host-installed Linux/systemd, FFmpeg, Icecast and local SQLite; it must not depend on managed radio, database, monitoring or cloud-platform accounts. See [Self-hosted deployment](ops/SELF-HOSTED-DEPLOYMENT.md), [Host bootstrap](ops/HOST-BOOTSTRAP.md), and run `python3 ops/self_hosted_preflight.py` on the configured host. This local check is not proof of public reachability or zero-cost hosting.

## Part 3 operations kit

See [Part 3 Operations Runbook](ops/PART3-OPERATIONS.md) for persistent data paths, fail-closed deployment preflight, hardened systemd startup, scheduled integrity-checked backups, verify-only restore, single-connection stream soak testing and bounded concurrent-listener smoke tests. The [independent public audio decode probe](ops/STREAM-AUDIO-DECODE-PROBE.md) checks a bounded sample from a real listener URL with local FFmpeg; it does not certify the full programme or capacity.

The state backup bundle includes JSON state and SQLite data; the separate weekly media archive covers the media library. Both are local to RF983-controlled storage and do not provide off-host disaster recovery. Stream soak and listener smoke checks measure byte delivery only; they do not decode audio or certify listener capacity. These tools do not constitute a live stream or a completed deployment.

## Part 3 operations kit

See [Part 3 Operations Runbook](ops/PART3-OPERATIONS.md) for:

- Persistent data-directory contract for JSON state, SQLite automation and media.
- Deployment preflight checks that reject public operator-API binds and weak placeholder tokens.
- Integrity-checked backup bundles containing JSON state and a SQLite online snapshot.
- Backup verification and controlled restore.
- Daily systemd backup timer and hardened one-shot service.
- A bounded, single-connection stream soak-test utility for use after a real listener URL exists.

These are host-readiness tools, not an audio broadcaster or a completed cloud deployment. Media backup is handled separately by the weekly local archive; it does not replace a separately controlled off-host disaster-recovery plan.

Run `python3 ops/media_preflight.py /var/lib/rf983/media` before enabling a new media batch. The optional FFprobe check detects supported files that do not contain a plausible audio stream; see [Media Integrity Preflight](docs/media-integrity-preflight.md). It does not verify language, rights, audio quality or public listener playback.


## Tests

```sh
python -m compileall -q engine ops
python -m unittest discover -s engine/tests -v
python -m unittest discover -s ops/tests -v
```

GitHub Actions runs engine and operations tests on Python 3.10–3.13. The engine CI installs FFmpeg and runs a real local audio-pipeline integration test: two generated WAV programme items are decoded through the production decoder command, handed sequentially to one persistent MP3 encoder, then decoded again to check PCM frame integrity and signal continuity. This uses a local file sink, not an Icecast server. See [Part 4 audio integration validation](docs/part4-audio-integration-validation.md) for scope and target-host acceptance steps. The engine CI installs FFmpeg and runs a real local audio-pipeline integration test: two generated WAV programme items are decoded through the production decoder command, handed sequentially to one persistent MP3 encoder, then decoded again to check PCM frame integrity and signal continuity. This uses a local file sink, not an Icecast server. See [Part 4 audio integration validation](docs/part4-audio-integration-validation.md) for scope and target-host acceptance steps. The engine CI installs FFmpeg and runs a real local audio-pipeline integration test: two generated WAV programme items are decoded through the production decoder command, handed sequentially to one persistent MP3 encoder, then decoded again to check PCM frame integrity and detect an unintended silent boundary. This uses a local file sink, not an Icecast server. See [Part 4 audio integration validation](docs/part4-audio-integration-validation.md) for the test scope and separate target-host acceptance steps.

## Known limitations and remaining work

- The playout runtime is implemented but still requires real-host Icecast and independent listener validation; no public stream endpoint or website integration is configured.
- The public website source is present in the separate RF983-Radio repository. Live website-to-engine integration still depends on deployed API/stream URLs, CORS configuration, and target-host validation.
- Scheduled programme playlist changes take effect at media-item boundaries. Due Malayalam news preempts an active intro within the bounded schedule polling interval, but waits for active music/fallback/programme media to finish naturally; target-host timing and end-to-end behaviour still require live validation. Exact timing and target-host behaviour still require live validation.
- Schedule conflict reports are advisory; operators must resolve overlapping programmes.
- The optional FFprobe preflight validates audio-stream structure when installed, but the normal catalogue still performs filesystem checks only. It does not prove that content is the intended language or that the file will play correctly through the live encoder.
- No crossfade, loudness normalization, operator pause/resume controls or distributed single-publisher enforcement. Operator skip is available, but still needs real-host workflow validation. Dynamic Icecast metadata requires host-configured admin credentials and validation against the actual server. PCM silence and clipping monitoring are local decoded-PCM diagnostics, not external listener measurements; they do not normalise gain or repair clipped source audio. Publisher restart backoff is process-local and still needs real-host failure testing.
- Health and incident history are recorded on authenticated health polls; there is no background alerting or listener-side stream decoder. Aggregate listener intelligence is an opt-in local Icecast counter sampler, not unique-listener analytics or a capacity certificate.
- News language is an operator-supplied `ml` label; audio-language verification is not implemented.
- SQLite is intended for one local engine process; multi-process concurrency and backup/restore need operational testing.
- The API uses a shared bearer token, not a full session system. HTTPS, secret rotation, browser-session protections and security review are required before network exposure. The built-in operator rate limiter is process-local; configure equivalent limits at the reverse proxy or edge, especially when requests arrive through a shared proxy address.
- The JSON/SQLite state bundle is separate from the weekly SHA-256-verified media archive. Both remain on the RF983-controlled host and do not provide off-host disaster recovery.
- The stream probe checks a bounded sample for HTTP delivery and basic container framing; it does not decode audio or certify capacity. The operations soak and listener tools check byte delivery only.
- systemd units, timer behaviour, backup restore and stream tests still require validation on the actual target host.

Passing domain/API/operations tests is not proof of an actual Icecast handshake, listener audio, gapless transitions or 24/7 reliability. Cloud deployment and production launch remain gated by target-host validation and website integration.
