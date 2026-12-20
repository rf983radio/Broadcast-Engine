# RF983 RADIO — Part 3 Cloud Readiness & Launch

Status: **In progress — deployment is gated by missing Part 1/Part 2 prerequisites.**
This document records the current repository evidence and must be updated as prerequisites are verified.

## Objective

Establish a zero-budget operating model for RF983 RADIO: one station, one continuous public stream, and one public player. The website and Broadcast Engine remain separate repositories and deployable components.

## Verified repository baseline (20 December 2026)

### Website — RF983-Radio

- Repository: https://github.com/rf983radio/RF983-Radio
- Default branch: `main`
- Current `main` tree contains only `README.md`.
- No website runtime, build command, public player, stream URL, or deployment artifact is present on `main`.

### Broadcast Engine

- Repository: https://github.com/rf983radio/Broadcast-Engine
- Default branch: `main`
- Current `main` contains:
  - `engine/server.py`: dependency-free Python control API.
  - `engine/tests/test_server.py`: API tests.
  - `ops/stream_healthcheck.py`: HTTP/audio-byte endpoint check.
  - This document and the repository README.

The README explicitly states that the current engine milestone is a control plane, not an audio broadcaster. It does not create, encode, relay, or host a stream. The health check only verifies an HTTP success response and receipt of bytes; it does not decode audio or prove continuity.

## Current Part 3 decision

**Do not provision or launch production infrastructure yet.** A cloud host cannot make the project operational while the website and actual audio pipeline are absent.

The correct next deployment gate is:
1. Complete and verify the Part 1 website foundation on its official repository.
2. Complete Part 2's actual audio pipeline, single public stream endpoint, website integration, scheduler and recovery.
3. Run the application tests and verify the public stream using real audio.
4. Only then select and provision free-tier infrastructure.

## Candidate zero-budget topology (not yet approved)

- **Website:** static hosting may be suitable once the actual website build is present. Cloudflare Pages is a candidate, not a confirmed deployment.
- **Broadcast Engine:** a continuously running Linux host is required for a 24/7 audio process. Oracle Cloud Always Free is a candidate only if account eligibility, region capacity, resource availability, and current terms are verified.
- **Audio:** exactly one public stream endpoint and one audio pipeline.
- **Metadata:** one read-only public metadata endpoint, separated from authenticated operator endpoints.
- **Monitoring:** external HTTP and stream checks plus host-level service, resource, disk, and log monitoring.

No provider is committed. No trial credits or paid resources are acceptable. If a provider cannot meet the requirements at ₹0, record a blocker rather than silently selecting a paid plan.

## Deployment prerequisites

| Prerequisite | Current evidence | Status |
|---|---|---|
| Website source and build/start commands | Main has README only | Blocked |
| Public player and single stream URL | Not implemented/verified on main | Blocked |
| Audio pipeline and stream server | README says no audio pipeline | Blocked |
| Audio format, bitrate, listener URL | Not established | Blocked |
| Metadata contract | Control API has `GET /api/now-playing`; no player integration | Partial |
| Engine runtime | Python 3.10+; stdlib-only control API | Known for control plane only |
| Engine state persistence | JSON file under `RF983_DATA_DIR` | Known for control plane only |
| Operator secret handling | `RF983_OPERATOR_TOKEN` required | Known; deployment hardening needed |
| Graceful restart/recovery | No verified audio service lifecycle | Blocked |
| Realistic CPU/RAM/egress profile | No stream/load test evidence | Blocked |
| Free-tier provider eligibility | Not checked against an account | Not started |

## Security baseline

- Never commit operator tokens, source passwords, or deployment credentials.
- Keep operator APIs private; do not expose the current bearer-token control API directly to the public internet.
- Use HTTPS for public website and metadata.
- Use least-privilege deployment credentials and provider secret storage.
- Restrict inbound ports to the minimum required.
- Do not put source credentials in browser configuration.
- Configure CORS only for the actual website origin.
- Add backups before using the JSON state store operationally.
- Review request validation, authentication, rate limits, audit logs, and CSRF/session design before exposing operator controls.

## Reliability and operations plan

After Part 2 supplies a real audio pipeline:
- Configure service startup on host reboot.
- Configure bounded process restart and graceful shutdown.
- Check both API health and actual audio bytes; add decode/continuity checks for launch.
- Rotate logs and monitor disk, memory, CPU, and egress.
- Back up configuration, playlists, metadata/state, and media indexes.
- Test restore on a clean host.
- Verify only one broadcast pipeline is active.
- Record a sustained test with duration, interruptions, and recovery time.
- Test representative concurrent listeners and measure resource/egress use.

A running process or HTTP 200 response is not proof that listeners can hear uninterrupted audio.

## CI added in Part 3

The Broadcast Engine repository will run its existing dependency-free unit tests and Python syntax checks in GitHub Actions on pushes and pull requests. CI is a code-quality gate only; it does not verify a live stream or cloud deployment.

## Launch acceptance criteria

Do not call RF983 RADIO cloud-deployed or production-ready until all of the following are evidenced:
1. Website deployed over HTTPS from the official website repository.
2. Engine deployed independently from the official Broadcast Engine repository.
3. Exactly one public stream URL and one player source verified.
4. Actual audio is playable and decodable from an external network.
5. Now-playing metadata matches the actual playing item.
6. Engine, stream, and website recovery have been tested.
7. Sustained playback and representative listener-load tests have passed.
8. Backups have been restored successfully.
9. Provider free-tier terms, region availability, bandwidth, and resource limits have been verified with no paid dependency.
10. Security review and known-issues report are complete.

## Current status

| Work item | Status |
|---|---|
| Repository baseline refreshed | Complete |
| Candidate topology documented | Complete — provisional |
| CI for existing engine tests | Implemented in this branch; pending GitHub Actions run |
| Website hosting | Blocked on website source |
| Audio host and stream deployment | Blocked on Part 2 audio pipeline |
| TLS and public metadata | Not started |
| Operator API hardening | Required before network exposure |
| Monitoring/restart/backups | Not implemented |
| Sustained stream and listener-load tests | Not possible yet |
| Production launch decision | Blocked |

## Decision gate

Part 3 infrastructure work may proceed only when the Part 1 website and Part 2 broadcast engine provide verifiable build/run commands, public stream and metadata contracts, and a real audio pipeline. Until then, only non-production CI, documentation, and deployment preparation are appropriate.
