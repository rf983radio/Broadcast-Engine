# Continuous watchdog operator API

The Operator Studio exposes the separate FFmpeg listener-side watchdog through authenticated read-only routes:

- `GET /api/v2/watchdog/status`
- `GET /api/v2/watchdog/events?limit=20`

Configure `RF983_WATCHDOG_STATUS_FILE` (default `/var/lib/rf983/watchdog-status.json`) and `RF983_WATCHDOG_EVENTS_FILE` (default `/var/log/rf983/watchdog-events.jsonl`) for the control API service. The watchdog writes these files; the API only reads them.

Reads are bounded, responses use field allowlists, free-text reasons redact HTTP(S) endpoints, and event limits are clamped to 1–100. Missing or malformed status is returned as unavailable/unknown, never healthy. Both routes require the operator bearer token.

The watchdog also detects extended digital silence in decoded audio. Its private
`last_probe` summary exposes only numeric silence duration metrics and a boolean
check flag; it never exposes the listener URL or audio. The default maximum
continuous silence is 3 seconds and can be changed with
`RF983_WATCHDOG_MAX_SILENCE_SECONDS` or the `--max-silence-seconds`
command-line override.

This watchdog is distinct from the Part 7 three-signal monitor at
`/api/v2/monitor/status`. Neither report by itself proves listener capacity or
uninterrupted service. No restart action is exposed.
