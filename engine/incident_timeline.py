"""Read-only correlation of RF983 operational incident sources."""
from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from monitor_status import read_report
from watchdog_status import read_events

_SECRET = re.compile(r"(?i)(bearer\\s+)[^\\s,;]+|(token|password|secret|authorization)(\\s*[:=]\\s*)[^\\s,;]+")
_URL = re.compile(r"https?://\\S+", re.IGNORECASE)


def _safe_text(value: Any, maximum: int = 180) -> str:
    if not isinstance(value, str):
        return ""
    text = _URL.sub("[endpoint redacted]", value)
    text = _SECRET.sub(lambda m: (m.group(1) or "") + (m.group(2) or "") + (m.group(3) or "") + "[redacted]", text)
    return "".join(ch for ch in text if ch >= " " or ch in "\\t")[:maximum]


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def build_timeline(health_items: list[dict[str, Any]], *,
                   monitor_path: str | Path | None = None,
                   watchdog_path: str | Path | None = None,
                   limit: int = 50) -> dict[str, Any]:
    """Merge local incident ledgers into a bounded, credential-safe timeline."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")

    monitor = read_report(monitor_path)
    watchdog_file = Path(watchdog_path or os.environ.get(
        "RF983_WATCHDOG_EVENTS_FILE", "/var/log/rf983/watchdog-events.jsonl"))
    watchdog = read_events(path=watchdog_file, limit=100)
    items: list[dict[str, Any]] = []

    for row in health_items[:200]:
        if not isinstance(row, dict):
            continue
        stamp = row.get("last_seen")
        if _timestamp(stamp) is None:
            continue
        code = _safe_text(row.get("code"), 80) or "operational_incident"
        severity = row.get("severity") if row.get("severity") in {"critical", "warning"} else "unknown"
        state = row.get("status") if row.get("status") in {"active", "resolved"} else "unknown"
        items.append({
            "at": stamp, "source": "engine_health", "event": code,
            "severity": severity, "state": state,
            "detail": ("Incident opened or observed: " + code)[:200],
            "occurrences": max(1, min(row.get("occurrences", 1), 1_000_000))
            if type(row.get("occurrences")) is int else 1,
        })
        resolved = row.get("resolved_at")
        if state == "resolved" and _timestamp(resolved):
            items.append({
                "at": resolved, "source": "engine_health", "event": code,
                "severity": severity, "state": "recovered",
                "detail": ("Incident recovered: " + code)[:200],
                "occurrences": 1,
            })

    monitor_available = bool(monitor.get("available"))
    for event in monitor.get("history", []) if monitor_available else []:
        if not isinstance(event, dict) or _timestamp(event.get("at")) is None:
            continue
        kind = event.get("event")
        if kind not in {"incident_opened", "recovered"}:
            continue
        items.append({
            "at": event["at"], "source": "independent_monitor",
            "event": kind, "severity": "warning" if kind == "incident_opened" else "info",
            "state": "active" if kind == "incident_opened" else "recovered",
            "detail": "Independent host monitor " + ("reported a fault." if kind == "incident_opened" else "reported recovery."),
            "occurrences": max(1, min(event.get("occurrences", 1), 1_000_000))
            if type(event.get("occurrences")) is int else 1,
        })

    watchdog_available = bool(watchdog.get("available"))
    for event in watchdog.get("items", []) if watchdog_available else []:
        if not isinstance(event, dict) or _timestamp(event.get("at")) is None:
            continue
        target = event.get("to")
        source_state = event.get("from")
        if target not in {"starting", "healthy", "degraded", "offline", "recovering", "stopped"}:
            continue
        reason = _safe_text(event.get("reason")) or "No additional reason recorded."
        items.append({
            "at": event["at"], "source": "public_audio_watchdog",
            "event": str(source_state or "unknown") + " → " + str(target),
            "severity": "info" if target == "healthy" else "critical" if target in {"offline", "stopped"} else "warning",
            "state": "recovered" if target == "healthy" else "active",
            "detail": reason,
            "occurrences": 1,
        })

    items.sort(key=lambda item: (_timestamp(item["at"]), item["source"], item["event"]), reverse=True)
    selected = items[:limit]
    return {
        "schema_version": 1,
        "checked_at": datetime.now().astimezone().isoformat(),
        "items": selected,
        "summary": {
            "returned": len(selected),
            "total_available": len(items),
            "sources": {
                "engine_health": True,
                "independent_monitor": monitor_available,
                "public_audio_watchdog": watchdog_available,
            },
        },
        "limitations": [
            "This is a correlation view of locally recorded events, not proof that every event source was continuously available.",
            "Timestamps come from the source systems; clock synchronization is not independently verified.",
            "The timeline is read-only and does not restart services, change schedules, or alter incident records.",
        ],
    }
