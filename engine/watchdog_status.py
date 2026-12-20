"""Credential-safe readers for the independent RF983 watchdog and monitor reports."""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

STATUS_FILE = Path(os.environ.get("RF983_WATCHDOG_STATUS_FILE", "/var/lib/rf983/watchdog-status.json"))
EVENT_FILE = Path(os.environ.get("RF983_WATCHDOG_EVENTS_FILE", "/var/log/rf983/watchdog-events.jsonl"))
MONITOR_FILE = Path(os.environ.get("RF983_MONITOR_REPORT_FILE", "/var/lib/rf983/monitor-report.json"))
STATES = {"starting", "healthy", "degraded", "offline", "recovering", "stopped"}
STATUS_FIELDS = ("service", "state", "updated_at", "last_checked_at", "checks",
                 "consecutive_failures", "consecutive_successes", "last_error", "last_probe")
EVENT_FIELDS = ("event", "from", "to", "at", "consecutive_failures",
                "consecutive_successes", "reason")
MONITOR_CHECKS = {"runtime_heartbeat", "control_api", "public_stream"}
MONITOR_EVENTS = {"incident_opened", "recovered"}


def _safe_object(path: Path, maximum: int) -> dict[str, Any] | None:
    try:
        if path.stat().st_size > maximum:
            return None
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else None
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
        return None


def _safe_detail(value: Any) -> str:
    if not isinstance(value, str):
        return "detail unavailable"
    value = re.sub(r"https?://\S+", "[endpoint redacted]", value)
    return value[:160]


def read_status(path: Path = STATUS_FILE, *, now: datetime | None = None,
                max_age: int | None = None) -> dict[str, Any]:
    value = _safe_object(path, 64_000)
    if value is None or value.get("state") not in STATES:
        return {"configured": path.exists(), "available": False, "state": "unknown",
                "message": "Watchdog status is not available or is invalid."}
    stamp = value.get("last_checked_at") or value.get("updated_at")
    try:
        if not isinstance(stamp, str) or len(stamp) > 64:
            raise ValueError("watchdog timestamp is missing")
        checked = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if checked.tzinfo is None:
            raise ValueError("watchdog timestamp must include a timezone")
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            raise ValueError("current time must include a timezone")
        age_limit = max_age if max_age is not None else int(os.environ.get("RF983_WATCHDOG_STATUS_MAX_AGE", "120"))
        if age_limit < 1:
            raise ValueError("watchdog age limit must be positive")
        age = (current.astimezone(timezone.utc) - checked.astimezone(timezone.utc)).total_seconds()
        if age < -60:
            raise ValueError("watchdog timestamp is in the future")
        stale = age > age_limit
    except (TypeError, ValueError, OverflowError):
        return {"configured": True, "available": False, "state": "unknown",
                "message": "Watchdog timestamp or freshness is invalid."}
    result = {key: value[key] for key in STATUS_FIELDS if key in value}
    result.update({"configured": True, "available": True, "stale": stale,
                   "age_seconds": round(max(0.0, age), 1)})
    probe = result.get("last_probe")
    safe_probe = {}
    if isinstance(probe, dict):
        for key in ("ok", "audio_decoded", "silence_checked"):
            if type(probe.get(key)) is bool:
                safe_probe[key] = probe[key]
        for key in ("decoded_seconds", "silence_seconds",
                    "max_silence_seconds", "silence_limit_seconds"):
            number = probe.get(key)
            if type(number) in (int, float) and 0 <= number <= 120:
                safe_probe[key] = number
        elapsed = probe.get("elapsed_seconds")
        if type(elapsed) in (int, float) and 0 <= elapsed <= 605:
            safe_probe["elapsed_seconds"] = elapsed
        intervals = probe.get("silence_intervals")
        if type(intervals) is int and 0 <= intervals <= 10_000:
            safe_probe["silence_intervals"] = intervals
    result["last_probe"] = safe_probe
    if stale:
        result["message"] = "Watchdog status is stale."
    return result


def read_events(path: Path = EVENT_FILE, limit: int = 20) -> dict[str, Any]:
    limit = max(1, min(int(limit), 100))
    try:
        if path.stat().st_size > 2_000_000:
            return {"available": False, "items": [], "message": "Incident log exceeds the safe read limit."}
        lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
    except FileNotFoundError:
        return {"available": False, "items": [], "message": "No watchdog incident log found."}
    except (OSError, UnicodeError):
        return {"available": False, "items": [], "message": "Watchdog incident log cannot be read."}
    items = []
    for line in lines:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict) or event.get("event") != "state_changed":
            continue
        safe = {key: event[key] for key in EVENT_FIELDS if key in event}
        if safe.get("to") not in STATES or safe.get("from") not in STATES:
            continue
        if "reason" in safe:
            safe["reason"] = _safe_detail(safe["reason"])
        items.append(safe)
    return {"available": True, "items": items}


def read_monitor_status(path: Path = MONITOR_FILE) -> dict[str, Any]:
    value = _safe_object(path, 64_000)
    if value is None or value.get("status") not in {"healthy", "degraded"}:
        return {"available": False, "status": "unknown",
                "message": "Independent monitor report is not configured or is invalid.",
                "checks": []}
    checks = []
    raw_checks = value.get("checks")
    if isinstance(raw_checks, list):
        for check in raw_checks[:3]:
            if not isinstance(check, dict) or check.get("name") not in MONITOR_CHECKS:
                continue
            checks.append({
                "name": check["name"],
                "ok": check.get("ok") is True,
                "detail": _safe_detail(check.get("detail")),
            })
    configuration = value.get("configuration")
    safe_configuration = {}
    if isinstance(configuration, dict):
        for key in ("control_endpoint_configured", "public_stream_configured",
                    "runtime_status_configured"):
            safe_configuration[key] = configuration.get(key) is True
    return {
        "available": True,
        "ok": value.get("ok") is True,
        "status": value["status"],
        "checked_at": _safe_detail(value.get("checked_at")),
        "checks": checks,
        "configuration": safe_configuration,
    }


def read_monitor_events(path: Path = MONITOR_FILE, limit: int = 20) -> dict[str, Any]:
    limit = max(1, min(int(limit), 100))
    value = _safe_object(path, 64_000)
    if value is None:
        return {"available": False, "items": [], "message": "Independent monitor report is unavailable."}
    history = value.get("history")
    if not isinstance(history, list):
        return {"available": True, "items": []}
    items = []
    for event in history[-limit:]:
        if not isinstance(event, dict) or event.get("event") not in MONITOR_EVENTS:
            continue
        status = event.get("status")
        if status not in {"healthy", "degraded"}:
            continue
        item = {
            "event": event["event"],
            "status": status,
            "at": _safe_detail(event.get("at")),
            "occurrences": max(1, min(int(event.get("occurrences", 1)), 1_000_000))
            if str(event.get("occurrences", 1)).isdigit() else 1,
        }
        items.append(item)
    return {"available": True, "items": items}
