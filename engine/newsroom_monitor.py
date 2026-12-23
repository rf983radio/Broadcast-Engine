"""Fail-closed monitoring for Part 7 scheduled newsroom releases.

This module consumes normalized schedule observations supplied by an adapter.
It deliberately does not query or mutate the scheduler database: no database
schema or runtime integration is assumed. It never approves or broadcasts news.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

VALID_GOVERNANCE = {"approved", "rejected", "pending", "unknown"}
VALID_VALIDATION = {"passed", "failed", "not_run", "unknown"}
VALID_BROADCAST = {"broadcast", "not_broadcast", "unknown"}


def _time(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be an ISO-8601 timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must include a timezone offset")
    return parsed.astimezone(timezone.utc)


def inspect_releases(records: Iterable[dict], *, now: str | None = None) -> dict:
    """Return a sanitized release-monitor snapshot from normalized observations.

    Required fields per record: schedule_id, news_id, starts_at, ends_at,
    governance_state, validation_state, broadcast_state. A missing news_id,
    failed validation, rejected/pending governance or an overdue unbroadcast
    slot is a blocker. A passed/approved scheduled item is NOT reported as
    broadcast unless broadcast_state explicitly says broadcast.
    """
    checked = _time(now, "now") if now else datetime.now(timezone.utc)
    items: list[dict[str, Any]] = []
    seen: set[str] = set()

    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise ValueError(f"records[{index}] must be an object")
        raw_schedule_id = record.get("schedule_id")
        if not isinstance(raw_schedule_id, str):
            raise ValueError(f"records[{index}].schedule_id must be a string")
        schedule_id = raw_schedule_id.strip()
        if not schedule_id:
            raise ValueError(f"records[{index}].schedule_id is required")
        if schedule_id in seen:
            raise ValueError(f"duplicate schedule_id: {schedule_id}")
        seen.add(schedule_id)

        start = _time(record.get("starts_at"), f"{schedule_id}.starts_at")
        end = _time(record.get("ends_at"), f"{schedule_id}.ends_at")
        if end <= start:
            raise ValueError(f"{schedule_id}.ends_at must be after starts_at")

        raw_news_id = record.get("news_id")
        if raw_news_id is not None and not isinstance(raw_news_id, str):
            raise ValueError(f"{schedule_id}.news_id must be a string or null")
        news_id = raw_news_id.strip() if isinstance(raw_news_id, str) else None
        news_id = news_id or None
        governance = str(record.get("governance_state") or "unknown").lower()
        validation = str(record.get("validation_state") or "unknown").lower()
        broadcast = str(record.get("broadcast_state") or "unknown").lower()
        if governance not in VALID_GOVERNANCE:
            governance = "unknown"
        if validation not in VALID_VALIDATION:
            validation = "unknown"
        if broadcast not in VALID_BROADCAST:
            broadcast = "unknown"

        blockers: list[str] = []
        ist_start = start.astimezone(timezone(timedelta(hours=5, minutes=30)))
        if (ist_start.minute not in {0, 30}
                or ist_start.second != 0 or ist_start.microsecond != 0):
            blockers.append("news_slot_not_on_half_hour_ist_grid")
        if (end - start).total_seconds() != 600:
            blockers.append("bulletin_duration_not_600_seconds")
        if not news_id:
            blockers.append("missing_news_reference")
        if governance != "approved":
            blockers.append("governance_" + governance)
        if validation != "passed":
            blockers.append("validation_" + validation)
        if broadcast == "broadcast":
            release_state = "broadcast_confirmed"
            if checked < start:
                blockers.append("broadcast_confirmation_precedes_slot_start")
        elif checked >= end:
            release_state = "missed_or_unconfirmed"
            blockers.append("slot_ended_without_broadcast_confirmation")
        elif checked >= start:
            release_state = "due_or_in_progress"
            if broadcast == "unknown":
                blockers.append("broadcast_state_unknown")
        else:
            release_state = "scheduled"
        if broadcast == "broadcast" and (governance != "approved" or validation != "passed" or not news_id):
            blockers.append("broadcast_record_has_inconsistent_release_evidence")

        items.append({
            "schedule_id": schedule_id,
            "news_id": news_id,
            "release_state": release_state,
            "governance_state": governance,
            "validation_state": validation,
            "broadcast_state": broadcast,
            "starts_at": start.isoformat(),
            "ends_at": end.isoformat(),
            "blockers": sorted(set(blockers)),
        })

    blocker_count = sum(bool(item["blockers"]) for item in items)
    confirmed = sum(item["release_state"] == "broadcast_confirmed" for item in items)
    state = "blocked" if blocker_count else "clear"
    return {
        "state": state,
        "checked_at": checked.isoformat(),
        "summary": {
            "scheduled": sum(item["release_state"] == "scheduled" for item in items),
            "due_or_in_progress": sum(item["release_state"] == "due_or_in_progress" for item in items),
            "broadcast_confirmed": confirmed,
            "missed_or_unconfirmed": sum(item["release_state"] == "missed_or_unconfirmed" for item in items),
            "with_blockers": blocker_count,
        },
        "items": items,
        "limitations": [
            "This report reflects only the observations supplied by its caller.",
            "A broadcast confirmation must come from a trusted playout/audit event; scheduling or validation is not proof of broadcast.",
            "Bulletin windows must be exactly 600 seconds and start on the Asia/Kolkata :00/:30 grid.",
            "This module does not approve content, change schedules, fetch sources, or publish audio.",
        ],
    }
