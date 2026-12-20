"""Safe reader for the independent Part 7 monitor report."""
from __future__ import annotations
import json, os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_PATH = "/var/lib/rf983/monitor-report.json"
CHECKS = {
    "runtime_heartbeat": "Local playout heartbeat",
    "control_api": "Control API",
    "public_stream": "Public listener stream",
}
def read_report(path: str | Path | None = None, *, now: datetime | None = None,
                max_age: int | None = None) -> dict[str, Any]:
    target = Path(path or os.environ.get("RF983_MONITOR_REPORT_FILE", DEFAULT_PATH))
    try:
        age_limit = max_age if max_age is not None else int(os.environ.get("RF983_MONITOR_REPORT_MAX_AGE", "120"))
        if age_limit < 1:
            return {"available": False, "state": "unavailable", "message": "Monitor report age limit is invalid.", "checks": [], "history": []}
        if target.stat().st_size > 256_000:
        if target.stat().st_size > 256_000:
            return {"available": False, "state": "unavailable", "message": "Monitor report exceeds the safe read limit.", "checks": [], "history": []}
        raw = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"available": False, "state": "unavailable", "message": "Independent monitor has not written a report yet.", "checks": [], "history": []}
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
        return {"available": False, "state": "unavailable", "message": "Monitor report cannot be read.", "checks": [], "history": []}
    if not isinstance(raw, dict) or not isinstance(raw.get("checks"), list):
        return {"available": False, "state": "unavailable", "message": "Monitor report has an invalid structure.", "checks": [], "history": []}
    parsed = None
    stamp = raw.get("checked_at")
    if isinstance(stamp, str) and len(stamp) <= 64:
        try: parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except ValueError: pass
    if parsed is None:
        return {"available": False, "state": "unavailable", "message": "Monitor report timestamp is invalid.", "checks": [], "history": []}
    if parsed.tzinfo is None:
        return {"available": False, "state": "unavailable", "message": "Monitor report timestamp must include a timezone.", "checks": [], "history": []}
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        return {"available": False, "state": "unavailable", "message": "Current time must include a timezone.", "checks": [], "history": []}
    raw_age = (current.astimezone(timezone.utc) - parsed.astimezone(timezone.utc)).total_seconds()
    if raw_age < -60:
        return {"available": False, "state": "unavailable", "message": "Monitor report timestamp is in the future.", "checks": [], "history": []}
    age = max(0, int(raw_age))
    checks = []
    for item in raw["checks"]:
        if not isinstance(item, dict) or item.get("name") not in CHECKS: continue
        checks.append({"name": item["name"], "label": CHECKS[item["name"]], "ok": item.get("ok") is True})
    if len(checks) != len(CHECKS) or len({x["name"] for x in checks}) != len(CHECKS):
        return {"available": False, "state": "unavailable", "message": "Monitor report is missing required checks.", "checks": [], "history": []}
    stale = age > age_limit
    healthy = raw.get("ok") is True and all(x["ok"] for x in checks)
    state = "stale" if stale else ("healthy" if healthy else "degraded")
    history = []
    source_history = raw.get("history", [])
    if isinstance(source_history, list):
        for item in source_history[-100:]:
            if not isinstance(item, dict) or item.get("event") not in {"incident_opened", "recovered"}: continue
            if item.get("status") not in {"healthy", "degraded"}: continue
            at = item.get("at")
            if isinstance(at, str) and len(at) <= 64:
                event = {"event": item["event"], "status": item["status"], "at": at}
                if isinstance(item.get("last_seen"), str): event["last_seen"] = item["last_seen"][:64]
                if isinstance(item.get("occurrences"), int): event["occurrences"] = max(1, min(item["occurrences"], 1_000_000))
                history.append(event)
    configuration = raw.get("configuration", {})
    if not isinstance(configuration, dict): configuration = {}
    return {"available": True, "state": state, "ok": healthy and not stale,
            "checked_at": stamp, "age_seconds": age, "stale": stale,
            "checks": checks, "history": history[-100:],
            "configuration": {key: bool(value) for key, value in configuration.items()
                              if key in {"control_endpoint_configured", "public_stream_configured", "runtime_status_configured"}}}
