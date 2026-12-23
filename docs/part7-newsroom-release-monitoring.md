# Part 7 — newsroom release monitoring

## Purpose
The release monitor is a fail-closed reporting layer for normalized schedule
observations. It distinguishes four important facts that must never be merged:
1. a slot exists in the schedule;
2. Part 5 governance says its story is approved;
3. Part 7 preflight validation passed; and
4. a trusted playout/audit event confirms that the item actually broadcast.

A scheduled, approved and validated item is still **not** a broadcast.

## Module contract
`engine.newsroom_monitor.inspect_releases(records, now=None)` accepts an
iterable of normalized dictionaries. Each record contains:
- `schedule_id`, `news_id`
- `starts_at`, `ends_at` (ISO-8601 with timezone)
- `governance_state`: approved, rejected, pending, unknown
- `validation_state`: passed, failed, not_run, unknown
- `broadcast_state`: broadcast, not_broadcast, unknown

Every start must align to :00 or :30 in Asia/Kolkata and every bulletin window must be exactly 600 seconds. The caller must map its real scheduler and audit data into this contract. This
PR intentionally does not guess the current SQLite schema or claim to be wired
to a live API. Unknown or missing evidence is reported as a blocker.

## Release rules
- Missing story reference, non-approved governance, or anything other than a
  passed validation is a blocker.
- An ended slot without explicit broadcast confirmation is
  `missed_or_unconfirmed`.
- A broadcast is counted only when the caller supplies
  `broadcast_state=broadcast`.
- A broadcast record with missing/failed approval or validation evidence is
  flagged as inconsistent.
- Off-grid starts, non-600-second windows, invalid timestamps, duplicate schedule IDs and timezone-naive timestamps
  are rejected rather than silently interpreted.

## Operations
The tests are part of the normal engine CI suite:
`python -m unittest discover -s engine/tests -v`

Before production wiring, the release operator must identify the authoritative
scheduler query and the trusted playout/audit event that proves broadcast.
Do not infer a broadcast from a scheduler transition, metadata update, or
successful preflight. Do not auto-retry, auto-approve or auto-publish based on
this report.

## Known limitations
This module is a tested pure monitoring component, not a background daemon,
alert-delivery service, database adapter or authenticated endpoint. It does not
fetch external news, generate Malayalam scripts, render audio, mutate Part 5
records, change Part 4 schedules or certify public listener playback.


## RF983 launch acceptance constraints

Every bulletin must start on an Asia/Kolkata half-hour boundary (`:00` or `:30`) and have an exact 600-second window. The normal engine CI suite discovers the monitor tests from `engine/tests`; do not keep them as a root-level standalone test file. A future runtime adapter must map the actual Part 5 approval record and a trusted Part 5 playout completion/audit event. Until that adapter exists, this monitor is an offline validation component only.
