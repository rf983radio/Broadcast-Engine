"""Read-only cross-layer schedule collision and news-preemption analysis."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from automation import AutomationError, parse_time
from automation_admin import list_news, list_programmes

MAX_WINDOW_DAYS = 93
MAX_ENTRIES = 1000
MAX_FINDINGS = 500


def _utc(value: str) -> datetime:
    return parse_time(value).astimezone(timezone.utc)


def analyze_schedule(store, recurring, start_value: str, end_value: str) -> dict[str, Any]:
    """Correlate one-off programmes, recurring occurrences and Malayalam news.

    Programme/programme and news/news overlaps are conflicts. News within a
    programme is an intentional scheduler pre-emption and is reported separately.
    This endpoint is advisory and never changes stored schedules or playback.
    """
    start, end = parse_time(start_value), parse_time(end_value)
    if end <= start:
        raise AutomationError("schedule analysis range end must be after start")
    start_utc, end_utc = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    if end_utc - start_utc > timedelta(days=MAX_WINDOW_DAYS):
        raise AutomationError(f"schedule analysis window cannot exceed {MAX_WINDOW_DAYS} days")

    entries: list[dict[str, Any]] = []
    for item in list_programmes(store):
        if not item.get("enabled"):
            continue
        item_start, item_end = _utc(item["start_at"]), _utc(item["end_at"])
        if item_start < end_utc and item_end > start_utc:
            entries.append({
                "occurrence_id": "programme:" + str(item["id"]),
                "id": str(item["id"]), "kind": "programme",
                "title": str(item["title"]), "start_at": item_start.isoformat(),
                "end_at": item_end.isoformat(), "timezone": str(item["timezone"]),
            })

    for item in list_news(store):
        if not item.get("enabled"):
            continue
        if item.get("language") != "ml":
            continue
        item_start = _utc(item["start_at"])
        duration = item.get("duration_seconds")
        if isinstance(duration, bool) or not isinstance(duration, int) or duration <= 0:
            raise AutomationError("stored news duration is invalid; repair the schedule record")
        item_end = item_start + timedelta(seconds=duration)
        if item_start < end_utc and item_end > start_utc:
            entries.append({
                "occurrence_id": "news:" + str(item["id"]),
                "id": str(item["id"]), "kind": "news",
                "title": str(item["title"]), "start_at": item_start.isoformat(),
                "end_at": item_end.isoformat(), "timezone": "UTC",
                "language": "ml",
            })

    for item in recurring.occurrences(start.isoformat(), end.isoformat(), max_occurrences=MAX_ENTRIES):
        item_start, item_end = _utc(item["start_at"]), _utc(item["end_at"])
        local_day = item["start_at"][:10]
        entries.append({
            "occurrence_id": "recurring:" + str(item["id"]) + ":" + local_day,
            "id": str(item["id"]), "kind": "recurring_programme",
            "title": str(item["title"]), "start_at": item_start.isoformat(),
            "end_at": item_end.isoformat(), "timezone": str(item["timezone"]),
        })

    if len(entries) > MAX_ENTRIES:
        raise AutomationError(
            f"schedule analysis contains more than {MAX_ENTRIES} entries; narrow the date range"
        )

    entries.sort(key=lambda item: (item["start_at"], item["end_at"], item["occurrence_id"]))
    conflicts: list[dict[str, Any]] = []
    notices: list[dict[str, Any]] = []
    active: list[tuple[dict[str, Any], datetime]] = []
    total_conflicts = total_notices = 0

    for current in entries:
        current_start, current_end = _utc(current["start_at"]), _utc(current["end_at"])
        active = [(item, item_end) for item, item_end in active if item_end > current_start]
        for previous, previous_end in active:
            overlap_start = max(_utc(previous["start_at"]), current_start)
            overlap_end = min(previous_end, current_end)
            left_news = previous["kind"] == "news"
            right_news = current["kind"] == "news"
            if left_news != right_news:
                news_item = current if right_news else previous
                programme_item = previous if right_news else current
                finding = {
                    "type": "scheduled_news_preemption",
                    "severity": "info",
                    "ids": [previous["id"], current["id"]],
                    "titles": [previous["title"], current["title"]],
                    "kinds": [previous["kind"], current["kind"]],
                    "overlap_start": overlap_start.isoformat(),
                    "overlap_end": overlap_end.isoformat(),
                    "message": "The Malayalam news bulletin is scheduled inside a programme and will pre-empt it at a media boundary.",
                }
                total_notices += 1
                if len(notices) < MAX_FINDINGS:
                    notices.append(finding)
            else:
                is_news_collision = left_news and right_news
                finding = {
                    "type": "overlapping_news_bulletins" if is_news_collision else "overlapping_programmes",
                    "severity": "critical" if is_news_collision else "warning",
                    "ids": [previous["id"], current["id"]],
                    "occurrence_ids": [previous["occurrence_id"], current["occurrence_id"]],
                    "titles": [previous["title"], current["title"]],
                    "kinds": [previous["kind"], current["kind"]],
                    "overlap_start": overlap_start.isoformat(),
                    "overlap_end": overlap_end.isoformat(),
                    "message": ("Two Malayalam news bulletins are scheduled simultaneously."
                                if is_news_collision else
                                "Two programme schedules are active simultaneously."),
                }
                total_conflicts += 1
                if len(conflicts) < MAX_FINDINGS:
                    conflicts.append(finding)
        active.append((current, current_end))

    return {
        "schema_version": 1,
        "range": {"from": start.isoformat(), "to": end.isoformat()},
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "entries": entries,
        "conflicts": conflicts,
        "notices": notices,
        "truncated": total_conflicts > len(conflicts) or total_notices > len(notices),
        "counts": {
            "entries": len(entries),
            "programmes": sum(x["kind"] == "programme" for x in entries),
            "recurring_occurrences": sum(x["kind"] == "recurring_programme" for x in entries),
            "news_bulletins": sum(x["kind"] == "news" for x in entries),
            "conflicts": total_conflicts,
            "notices": total_notices,
        },
        "limitations": [
            "Analysis is read-only and does not block schedule writes or alter playback.",
            "News/programme overlap is reported as planned pre-emption, not a conflict; the playout engine applies news at a media boundary.",
            "Recurring occurrences use the host's installed IANA timezone database; clock and timezone database accuracy are not independently verified.",
            "A clean report does not certify public stream availability or prove that scheduled media is playable.",
        ],
    }
