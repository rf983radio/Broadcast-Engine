#!/usr/bin/env python3
"""Read-only, fail-closed audit of RF983's 30-minute Malayalam news cadence."""
from __future__ import annotations

import argparse
import json
import sqlite3
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

INTERVAL_MINUTES = 30
BULLETIN_DURATION_SECONDS = 600
MAX_WINDOW = timedelta(days=7)
STATION_TIMEZONE = "Asia/Kolkata"


def _aware(value: object, field: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError(field + "_must_be_iso_timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(field + "_must_be_iso_timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(field + "_must_include_timezone")
    return parsed


def _aligned(value: datetime) -> bool:
    return value.minute in (0, 30) and value.second == 0 and value.microsecond == 0


def audit_news_cadence(
    news_items: list[dict],
    start_at: str,
    end_at: str,
    station_timezone: str = STATION_TIMEZONE,
) -> dict:
    """Require one enabled 10-minute Malayalam bulletin at every half-hour slot.

    The interval is half-open [start_at, end_at). Slots are evaluated in the
    station's IANA timezone; stored timestamps are compared as absolute instants.
    This function is advisory/read-only and never changes schedules or playback.
    """
    try:
        zone = ZoneInfo(station_timezone)
    except (ZoneInfoNotFoundError, TypeError) as exc:
        raise ValueError("station_timezone_must_be_valid_iana_zone") from exc

    start = _aware(start_at, "start_at").astimezone(zone)
    end = _aware(end_at, "end_at").astimezone(zone)
    if end <= start:
        raise ValueError("end_at_must_be_after_start_at")
    if end - start > MAX_WINDOW:
        raise ValueError("cadence_window_cannot_exceed_seven_days")
    if not _aligned(start) or not _aligned(end):
        raise ValueError("cadence_window_must_align_to_station_half_hours")

    slots = []
    cursor = start
    while cursor < end:
        slots.append(cursor)
        cursor += timedelta(minutes=INTERVAL_MINUTES)

    by_slot: dict[datetime, list[dict]] = {slot: [] for slot in slots}
    findings: list[dict] = []
    zone_start, zone_end = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    seen_news_ids: set[str] = set()

    if not isinstance(news_items, list):
        raise ValueError("news_items_must_be_a_list")

    for item in news_items:
        if not isinstance(item, dict):
            findings.append({"code": "news_record_malformed"})
            continue
        enabled = item.get("enabled")
        if isinstance(enabled, bool):
            if not enabled:
                continue
        elif type(enabled) is int and enabled in (0, 1):
            if enabled == 0:
                continue
        else:
            findings.append({
                "code": "news_enabled_flag_invalid",
                "news_id": str(item.get("id", "unknown"))[:128],
            })
            continue
        try:
            item_start = _aware(item.get("start_at"), "news_start_at")
            duration = item.get("duration_seconds")
            if isinstance(duration, bool) or not isinstance(duration, int) or duration <= 0:
                raise ValueError("news_duration_must_be_positive_integer")
        except ValueError as exc:
            findings.append({
                "code": "news_record_invalid",
                "news_id": str(item.get("id", "unknown"))[:128],
                "reason": str(exc),
            })
            continue

        instant = item_start.astimezone(timezone.utc)
        if not (zone_start <= instant < zone_end):
            continue
        local_start = instant.astimezone(zone)
        raw_news_id = item.get("id")
        news_id = str(raw_news_id).strip() if raw_news_id is not None and not isinstance(raw_news_id, bool) else ""
        if not news_id or len(news_id) > 128:
            findings.append({"code": "news_id_invalid"})
            continue
        if news_id in seen_news_ids:
            findings.append({"code": "duplicate_news_id", "news_id": news_id})
            continue
        seen_news_ids.add(news_id)
        if item.get("language") != "ml":
            findings.append({"code": "non_malayalam_news", "news_id": news_id})
            continue
        if not _aligned(local_start):
            findings.append({"code": "off_cadence_bulletin", "news_id": news_id,
                             "start_at": local_start.isoformat()})
            continue
        slot = local_start.replace(second=0, microsecond=0)
        if slot not in by_slot:
            findings.append({"code": "bulletin_outside_expected_slot", "news_id": news_id})
            continue
        if duration != BULLETIN_DURATION_SECONDS:
            findings.append({
                "code": "bulletin_duration_mismatch",
                "news_id": news_id,
                "expected_duration_seconds": BULLETIN_DURATION_SECONDS,
                "duration_seconds": duration,
            })
        if duration > INTERVAL_MINUTES * 60:
            findings.append({"code": "bulletin_exceeds_cadence_interval",
                             "news_id": news_id, "duration_seconds": duration})
        by_slot[slot].append({"id": news_id, "duration_seconds": duration})

    missing = []
    duplicates = []
    scheduled = []
    for slot in slots:
        matches = by_slot[slot]
        if not matches:
            missing.append(slot.isoformat())
        elif len(matches) > 1:
            duplicates.append({"slot": slot.isoformat(),
                               "news_ids": [item["id"] for item in matches]})
        else:
            scheduled.append({"slot": slot.isoformat(), "news_id": matches[0]["id"],
                              "duration_seconds": matches[0]["duration_seconds"]})

    if missing:
        findings.append({"code": "missing_bulletin_slots", "slots": missing})
    if duplicates:
        findings.append({"code": "duplicate_bulletin_slots", "slots": duplicates})

    return {
        "schema_version": 1,
        "ok": not findings,
        "decision": "GO" if not findings else "NO_GO",
        "policy": {"interval_minutes": INTERVAL_MINUTES,
                   "bulletin_duration_seconds": BULLETIN_DURATION_SECONDS,
                   "language": "ml", "station_timezone": station_timezone,
                   "window": "[start_at, end_at)"},
        "range": {"from": start.isoformat(), "to": end.isoformat()},
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "summary": {"expected_slots": len(slots), "scheduled_slots": len(scheduled),
                    "missing_slots": len(missing), "duplicate_slots": len(duplicates),
                    "findings": len(findings)},
        "scheduled": scheduled,
        "findings": findings,
        "limitations": [
            "This checks scheduled metadata only; it does not prove the bulletin audio is playable or actually broadcast.",
            "It does not verify editorial accuracy, source permission, copyright or spoken-language content.",
            "Run the separate content-governance, rights, audio-decode and live-stream acceptance checks.",
        ],
    }


def _database_fingerprint(path: Path) -> tuple[int, int, int, int, int] | None:
    """Return stable identity and mutation metadata without following a symlink."""
    try:
        info = path.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return (
        info.st_dev, info.st_ino, info.st_size,
        info.st_mtime_ns, info.st_ctime_ns,
    )


def run_audit(database: str | Path, start_at: str, end_at: str,
              station_timezone: str = STATION_TIMEZONE) -> dict:
    """Read enabled news rows read-only and reject a replaced or changing database."""
    path = Path(database).expanduser().absolute()
    try:
        initial_info = path.lstat()
    except OSError:
        return {"ok": False, "decision": "NO_GO", "error": "automation_database_unavailable"}
    if not stat.S_ISREG(initial_info.st_mode):
        return {"ok": False, "decision": "NO_GO", "error": "automation_database_must_be_regular_file"}
    before = (
        initial_info.st_dev, initial_info.st_ino, initial_info.st_size,
        initial_info.st_mtime_ns, initial_info.st_ctime_ns,
    )

    uri = "file:" + quote(str(path), safe="/") + "?mode=ro"
    schema_valid = False
    rows = []
    try:
        with sqlite3.connect(uri, uri=True, timeout=5) as db:
            db.execute("PRAGMA query_only=ON")
            columns = {row[1] for row in db.execute("PRAGMA table_info(news)")}
            required = {"id", "language", "start_at", "duration_seconds", "enabled"}
            schema_valid = required.issubset(columns)
            if schema_valid:
                rows = db.execute(
                    "SELECT id,language,start_at,duration_seconds,enabled FROM news ORDER BY start_at,id"
                ).fetchall()
    except sqlite3.Error:
        return {"ok": False, "decision": "NO_GO", "error": "automation_database_read_failed"}

    after = _database_fingerprint(path)
    if after is None or after != before:
        return {
            "ok": False, "decision": "NO_GO",
            "error": "automation_database_changed_during_audit",
        }
    if not schema_valid:
        return {"ok": False, "decision": "NO_GO", "error": "news_table_schema_invalid"}

    items = [{"id": row[0], "language": row[1], "start_at": row[2],
              "duration_seconds": row[3], "enabled": row[4]} for row in rows]
    try:
        return audit_news_cadence(items, start_at, end_at, station_timezone)
    except ValueError as exc:
        return {"ok": False, "decision": "NO_GO", "error": str(exc)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, help="Existing Part 4 automation SQLite database")
    parser.add_argument("--from", dest="start_at", required=True, help="Inclusive timezone-aware ISO timestamp")
    parser.add_argument("--to", dest="end_at", required=True, help="Exclusive timezone-aware ISO timestamp")
    parser.add_argument("--timezone", default=STATION_TIMEZONE, help="Station IANA timezone")
    args = parser.parse_args()
    report = run_audit(args.database, args.start_at, args.end_at, args.timezone)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
