# Operator monitor centre

The Operator Studio reads the independent Part 7 host monitor through two authenticated control API routes:

- GET /api/v2/monitor/status
- GET /api/v2/monitor/history?limit=20

The reader consumes the private JSON report written by ops/continuous_monitor.py. Configure RF983_MONITOR_REPORT_FILE on the control API service (default /var/lib/rf983/monitor-report.json). RF983_MONITOR_REPORT_MAX_AGE controls freshness in seconds (default 120). The UI refreshes the report and recent transitions alongside other operational data.

The API exposes only three named checks (runtime heartbeat, control API, public listener), their pass/fail state, report timestamp/age, a bounded transition history, and allowlisted configuration-presence booleans. It does not expose arbitrary report details, stream URLs, credentials, or file paths. Reads are bounded to 256 KB; history is capped at 100 entries. Missing, malformed, incomplete, or stale reports fail closed and cannot be presented as healthy.

## Reading the dashboard
- Healthy: all three checks passed and the report is fresh.
- Degraded: one or more checks failed.
- Stale: the monitor report is older than the configured freshness limit.
- Unavailable: no valid report is present.

The dashboard does not start, stop, or restart the monitor or playout. Install and operate Part 7 using docs/part-7-independent-monitor.md. This feature does not deploy services or prove continuous uptime, stream decoding, listener capacity, or 24/7 readiness.
