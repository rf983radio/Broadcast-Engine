# RF983 RADIO — Broadcast Engine

## Part 2 development status

The repository now has an initial control API and a separate automation domain core. It is **not yet a functioning audio broadcast engine**: it does not create, encode, relay, or host an audio stream.

## Implemented

- Dependency-free Python HTTP control API with health and now-playing read endpoints.
- Operator-token protected playlist, programme, news and metadata writes.
- JSON state persistence for the initial control API.
- SQLite automation store for tracks, ordered playlists, programmes, news and playback history.
- Media path validation that rejects path traversal, missing/empty files and unsupported extensions.
- Multilingual playlist track metadata and recent-track cooldown rotation.
- Malayalam-only news records and news-over-programme schedule priority.
- Programme playlist selection using timezone-aware one-off schedule windows.
- Single next-play decision planner and optional validated fallback selection.
- Schedule operations, conflict reporting and operator API tests.
- Unit test suite and GitHub Actions workflows for Python and operational utilities.

## Run the control API locally

Python 3.11+ is recommended. No third-party packages are required.

```sh
export RF983_OPERATOR_TOKEN='replace-with-a-long-random-secret'
export RF983_HOST='127.0.0.1'
export RF983_PORT='8783'
python engine/server.py
```

All write requests require `Authorization: Bearer <token>`. Keep the service bound to localhost until a properly secured deployment/reverse-proxy design is completed. Never commit the token.

## Automation core

See [Part 2 Automation Core](docs/part-2-automation-core.md).

The automation domain is exposed through authenticated `/api/v2` operator routes. It remains **not connected to an audio pipeline**; the preview endpoint returns a planning decision only.

## Part 3 operations kit

See [Part 3 Operations Runbook](ops/PART3-OPERATIONS.md) for:

- Persistent data-directory contract for JSON state, SQLite automation and media.
- Deployment preflight checks that reject public operator-API binds and weak placeholder tokens.
- Integrity-checked backup bundles containing JSON state and a SQLite online snapshot.
- Backup verification and controlled restore.
- Daily systemd backup timer and hardened one-shot service.
- A bounded, single-connection stream soak-test utility for use after a real listener URL exists.

These are host-readiness tools, not an audio broadcaster or a completed cloud deployment. Backup bundles do not include media files; media needs a separately approved, rights-aware storage and backup plan.

## Tests

```sh
python -m compileall -q engine ops
python -m unittest discover -s engine/tests -v
python -m unittest discover -s ops/tests -v
```

GitHub Actions runs engine and operations tests on supported Python versions.

## Known limitations and remaining work

- No audio pipeline, public stream endpoint or website integration is implemented.
- The website repository currently contains only its README; no Part 1 website source is available to preserve or integrate.
- The automation planner is not connected to audio output; no real playback, crossfade, automatic transitions, fallback handoff, stream recovery or exactly-one-process enforcement exists yet.
- No media decoder/codec validation; extension and file checks do not prove that a file can play.
- News language is an operator-supplied `ml` label; audio-language verification is not implemented.
- Current schedules are one-off absolute windows; recurring schedule rules and full operator editing workflows remain incomplete.
- The initial API uses a shared bearer token, not a full session/role system. HTTPS, secret rotation, rate limiting, browser-session protections and security review are required before network exposure.
- The new backup bundle protects JSON and SQLite state only, not media files or off-host recovery.
- The stream soak tool checks byte delivery over one HTTP connection; it does not decode audio or test concurrent listener capacity.
- systemd units, timer behaviour, backup restore and soak tests still require validation on the actual target host.

Do not interpret passing domain/API/operations tests as proof of a live broadcast or 24/7 reliability. Cloud deployment and production launch remain gated by the missing website and audio pipeline.
