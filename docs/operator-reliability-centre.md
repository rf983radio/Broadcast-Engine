# Operator reliability centre

The Operator Studio now distinguishes three independent views:

1. **Engine health and incidents** — internal control-plane diagnostics.
2. **Continuous public-stream watchdog** — FFmpeg-backed listener-side decode checks and state transitions.
3. **Part 7 continuity monitor** — a separate monitor that requires a fresh playing heartbeat, a healthy local control API response, and a recognisable public audio sample.

These are not interchangeable. A healthy local playout heartbeat does not prove that the public listener can receive audio.

## Watchdog configuration

Configure `RF983_WATCHDOG_STATUS_FILE` (default `/var/lib/rf983/watchdog-status.json`) and `RF983_WATCHDOG_EVENTS_FILE` (default `/var/log/rf983/watchdog-events.jsonl`) on the control API service. The watchdog writes these files; the API only reads them.

Authenticated endpoints:
- `GET /api/v2/watchdog/status`
- `GET /api/v2/watchdog/events?limit=20`

## Part 7 monitor configuration

Configure `RF983_MONITOR_REPORT_FILE` (default `/var/lib/rf983/monitor-report.json`) on the control API service. The independent monitor writes the report; the API reads it without accepting paths from requests.

Authenticated endpoints:
- `GET /api/v2/monitor/status`
- `GET /api/v2/monitor/events?limit=20`

Missing, oversized, malformed, or unrecognised reports are shown as unavailable, never healthy. File reads are capped at 64 KB for snapshots and 2 MB for watchdog event logs. The API allowlists fields, limits event results to 100, and redacts endpoint URLs from free-text details. All endpoints require the operator bearer token.

## Interpreting signals

- Local playout healthy + public monitor degraded: investigate the listener mount, streaming server, DNS, TLS, firewall and network path before restarting the publisher.
- Runtime heartbeat stale + control API unavailable: inspect the engine host and service state.
- All monitor checks healthy: the latest bounded audio sample decoded; this is not a capacity test or uptime guarantee.

No listener count is inferred from a probe connection. No remote restart control is exposed. Review filesystem permissions so only the monitor/watchdog and operator API service account can access their private reports. This feature does not deploy services or create a public stream endpoint.
