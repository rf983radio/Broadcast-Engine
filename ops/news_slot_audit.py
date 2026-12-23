"""Read-only audit of Malayalam news bulletins against RF983's :00/:30 IST slots."""
from __future__ import annotations

import argparse
import json
import sqlite3
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
UTC = ZoneInfo("UTC")


class NewsSlotAuditError(ValueError):
    """Invalid audit window or unreadable news schedule."""


def _aware(value: str, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise NewsSlotAuditError(f"{field} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise NewsSlotAuditError(f"{field} must include a timezone offset")
    return parsed


def expected_slots(start: datetime, end: datetime) -> list[datetime]:
    """Return half-hour IST boundaries in [start, end)."""
    if start.tzinfo is None or end.tzinfo is None:
        raise NewsSlotAuditError("audit window timestamps must be timezone-aware")
    local_start, local_end = start.astimezone(IST), end.astimezone(IST)
    if local_end <= local_start:
        raise NewsSlotAuditError("audit end must be after audit start")
    for label, value in (("start", local_start), ("end", local_end)):
        if value.minute not in (0, 30) or value.second or value.microsecond:
            raise NewsSlotAuditError(f"audit {label} must align to a :00 or :30 IST boundary")
    slots = []
    cursor = local_start
    while cursor < local_end:
        slots.append(cursor)
        cursor += timedelta(minutes=30)
    return slots


def audit_news_rows(rows: list[dict], start: datetime, end: datetime) -> dict:
    """Audit preloaded news rows; no database writes or media access."""
    slots = expected_slots(start, end)
    slot_keys = {slot.isoformat(): slot for slot in slots}
    grouped: dict[str, list[dict]] = defaultdict(list)
    off_cadence = []
    disabled = []
    invalid = []
    normalized = []

    for row in rows:
        try:
            when = _aware(row["start_at"], "news start_at").astimezone(IST)
            duration = row["duration_seconds"]
            if isinstance(duration, bool) or not isinstance(duration, int) or duration <= 0:
                raise NewsSlotAuditError("duration_seconds must be a positive integer")
            language = row["language"]
            if language != "ml":
                invalid.append({"id": row.get("id"), "reason": "news language is not Malayalam (ml)"})
            item = {
                "id": str(row["id"]),
                "title": str(row["title"]),
                "start_at_ist": when.isoformat(),
                "duration_seconds": duration,
                "language": language,
                "enabled": bool(row["enabled"]),
            }
            normalized.append(item)
            if not item["enabled"]:
                disabled.append(item)
                continue
            if when < slots[0] or when >= slots[-1] + timedelta(minutes=30):
                continue
            if when.minute not in (0, 30) or when.second or when.microsecond:
                off_cadence.append(item)
                continue
            key = when.isoformat()
            if key in slot_keys:
                grouped[key].append(item)
            else:
                off_cadence.append(item)
        except (KeyError, TypeError, NewsSlotAuditError) as exc:
            invalid.append({"id": row.get("id"), "reason": str(exc)})

    missing = []
    duplicates = []
    overlaps = []
    for slot in slots:
        items = grouped.get(slot.isoformat(), [])
        if not items:
            missing.append(slot.isoformat())
        elif len(items) > 1:
            duplicates.append({"slot_ist": slot.isoformat(), "news_ids": [x["id"] for x in items]})
        for item in items:
            if item["duration_seconds"] > 1800:
                overlaps.append({
                    "news_id": item["id"],
                    "slot_ist": slot.isoformat(),
                    "duration_seconds": item["duration_seconds"],
                    "overlap_seconds": item["duration_seconds"] - 1800,
                })

    passed = not (missing or duplicates or off_cadence or invalid or overlaps)
    return {
        "schema_version": 1,
        "timezone": "Asia/Kolkata",
        "slot_interval_minutes": 30,
        "window_start_ist": slots[0].isoformat(),
        "window_end_exclusive_ist": slots[-1].isoformat(),
        "expected_slot_count": len(slots),
        "audited_enabled_bulletins": sum(len(v) for v in grouped.values()) + len(off_cadence),
        "audit_pass": passed,
        "missing_slots": missing,
        "duplicate_slots": duplicates,
        "off_cadence_bulletins": off_cadence,
        "disabled_bulletins": disabled,
        "invalid_records": invalid,
        "bulletins_overrunning_next_slot": overlaps,
        "limitations": [
            "This audits stored schedule metadata only; it does not prove the bulletin audio exists, decodes, is editorially approved, or is rights-cleared.",
            "This does not prove the live scheduler selected or played a bulletin at its slot.",
            "A passing audit is not production launch approval.",
        ],
    }


def audit_database(database: str | Path, start: datetime, end: datetime) -> dict:
    path = Path(database).expanduser().resolve()
    if not path.is_file():
        raise NewsSlotAuditError(f"database file does not exist: {path}")
    uri = path.as_uri() + "?mode=ro"
    try:
        with sqlite3.connect(uri, uri=True) as db:
            db.row_factory = sqlite3.Row
            rows = [dict(row) for row in db.execute(
                "SELECT id,title,language,start_at,duration_seconds,enabled FROM news"
            ).fetchall()]
    except sqlite3.Error as exc:
        raise NewsSlotAuditError(f"could not read news schedule: {exc}") from exc
    return audit_news_rows(rows, start, end)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    parser.add_argument("--from", dest="start", required=True, help="Inclusive ISO timestamp with offset")
    parser.add_argument("--to", dest="end", required=True, help="Exclusive ISO timestamp with offset")
    args = parser.parse_args()
    try:
        report = audit_database(args.database, _aware(args.start, "from"), _aware(args.end, "to"))
    except NewsSlotAuditError as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report["audit_pass"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
