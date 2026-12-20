# RF983 RADIO — Broadcast Engine

## Part 2 development status

This repository currently contains the first control-plane milestone. It is **not yet a functioning audio broadcast engine** and does not create, encode, relay, or host an audio stream.

### Current implementation

- Dependency-free Python HTTP control API.
- Health and now-playing read endpoints.
- Operator-token protected playlist, programme, news, and metadata writes.
- JSON file persistence with atomic replacement.
- Malayalam news entries are tagged `ml`.
- Basic request-size and field validation.

### Run locally

Python 3.10+ is recommended. No third-party packages are required.

```sh
export RF983_OPERATOR_TOKEN='replace-with-a-long-random-secret'
export RF983_HOST='127.0.0.1'
export RF983_PORT='8783'
python engine/server.py
```

Use `Authorization: Bearer <token>` for operator write requests. Keep the service bound to localhost until a properly secured deployment/reverse-proxy design is completed. Do not commit the token.

### API

- `GET /health`
- `GET /api/now-playing`
- `GET /api/playlists`
- `GET /api/programmes`
- `GET /api/news`
- `GET /api/events`
- `POST /api/now-playing`
- `POST /api/playlists`
- `POST /api/programmes`
- `POST /api/news`

All POST requests require the operator bearer token and JSON bodies.

### Important limitations / next work

- No audio pipeline or public stream endpoint is implemented.
- No website integration has been made; the website repository must be inspected before adding client code.
- No scheduler, media scanner, playlist rotation, automatic transitions, fallback audio, or stream recovery yet.
- Programme time values are stored but not yet validated or executed by a scheduler.
- News language is labelled Malayalam in records; actual media-language verification is not implemented.
- The initial API token is a shared bearer secret, not a full user/session system. HTTPS, secret rotation, rate limiting, CSRF protections for browser sessions, and audit hardening are required before any network exposure.
- The JSON store is suitable only for a small local prototype; add backups and concurrency/locking strategy before multi-process use.

### Tests

Run from the repository root:

```sh
python -m unittest discover -s engine/tests -v
```

Do not interpret passing API tests as proof of live broadcast or 24/7 reliability.
