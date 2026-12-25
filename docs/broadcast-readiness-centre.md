# Broadcast Readiness Centre

The authenticated `GET /api/v2/diagnostics` endpoint provides a consolidated snapshot for Operator Studio.

## Checks

- Control API request handling.
- SQLite quick integrity check and enabled catalogue counts.
- Media-library file existence, non-empty file and supported-extension validation.
- Fresh local playout runtime status.
- Independent host-monitor report freshness and state.
- Independent public audio decode watchdog state.
- Presence of `RF983_PUBLIC_STREAM_URL` configuration.

The report returns `ready`, `degraded` or `blocked`, plus per-check `pass`, `warn` or `fail` states. It excludes filesystem paths, media paths, stream URLs, credentials, process identifiers and raw exception messages.

## Interpretation and limitations

A configured public URL is deliberately only a warning: this endpoint does not connect to it. Use the separate stream probe and independent audio decode watchdog for listener-side checks. A healthy local playout status is not proof of listener playback. This snapshot does not test cloud uptime, listener capacity, long-duration stability or 24/7 operation.

A missing/stale runtime or independent monitor blocks readiness. A missing watchdog is a warning, never a success; an invalid, future-dated or stale watchdog report blocks readiness. Runtime and monitor reports also reject future-dated timestamps, and local status readers enforce bounded file sizes. The report is an operator diagnostic aid, not a deployment approval or production certification.
