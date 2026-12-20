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
- Unit test suite and GitHub Actions workflow for Python 3.11 and 3.12.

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

The automation domain is exposed through authenticated `/api/v2` operator routes. Playlist and schedule reports are read-only operational views; the preview endpoint only returns a planning decision and never starts playback.

## Tests

```sh
python -m compileall -q engine ops
python -m unittest discover -s engine/tests -v
```

GitHub Actions runs the repository's configured Python compile and unit-test checks.

## Known limitations and remaining Part 2 work

- No audio pipeline, public stream endpoint or website integration is implemented.
- The website repository currently contains only its README; no Part 1 website source is available to preserve or integrate.
- Automation domain logic is not yet wired into the HTTP API.
- No recurring schedule rules, programme/news editing or deletion endpoints, browser-based operator studio, full user/session authentication, or role management yet. Schedule conflict reports are advisory and do not automatically resolve overlapping programmes.
- Media audit is available in `ops/media_audit.py` (requires FFmpeg/ffprobe) to probe and fully decode supported files; this is a point-in-time integrity check, not proof of successful streaming.
- No live playback, crossfade, automatic transitions, fallback handoff, stream recovery or exactly-one-process enforcement yet. The new deployment preflight checks prerequisites but does not implement or prove the audio pipeline.
- News language is an operator-supplied `ml` label; audio-language verification is not implemented.
- SQLite is intended for one local engine process; multi-process concurrency and backup/restore need operational testing.
- The initial API uses a shared bearer token, not a full session system. HTTPS, secret rotation, rate limiting, browser-session protections and security review are required before network exposure.

Do not interpret passing domain/API tests as proof of a live broadcast or 24/7 reliability. Cloud deployment and production launch remain Part 3 work.
