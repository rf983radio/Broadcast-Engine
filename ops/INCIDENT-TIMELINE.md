# Unified operator incident timeline

The authenticated Operator Studio endpoint `GET /api/v2/incident-timeline?limit=50`
merges three locally recorded sources into one newest-first event list:

- Engine health incidents from the SQLite incident ledger, including recovery markers.
- Independent host monitor transitions from the monitor report.
- Public audio watchdog state transitions from its local JSONL event log.

The response is bounded (1–100 events), labels the originating subsystem, includes source availability, and redacts endpoint URLs and credential-like values. The endpoint is read-only. The Operator Studio refreshes the view with its other health panels.

## Configuration

It reuses the existing RF983 local paths:

- `RF983_HEALTH_DB` for the engine incident ledger.
- `RF983_MONITOR_REPORT_FILE` for the independent monitor report.
- `RF983_WATCHDOG_EVENTS_FILE` for public audio watchdog transitions.

No new daemon, database, hosted monitoring product, webhook or external account is introduced.

## Interpretation and limitations

An unavailable source is shown as unavailable; it is not counted as healthy. The timeline sorts by source timestamps but does not prove that host clocks are synchronized. It only correlates events that the local services actually recorded. A quiet timeline is not evidence that the station is healthy or that no outage occurred. Use the current health, monitor, watchdog and readiness panels alongside it.

The timeline never restarts playout, edits incident history, or changes configuration.
