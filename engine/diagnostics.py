"""Consolidated, fail-closed operational readiness report for RF983 RADIO.

This snapshot is not a live-stream certification. A configured public URL is
reported as configured, never as audio-verified.
"""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from monitor_status import read_report
from playout_status import RuntimeStatus
from watchdog_status import read_status


def _check(key: str, label: str, state: str, detail: str) -> dict[str, str]:
    return {"key": key, "label": label, "state": state, "detail": detail[:240]}


def build_report(store: Any, *, runtime_path: str | Path | None = None,
                 monitor_path: str | Path | None = None,
                 watchdog_path: str | Path | None = None,
                 media_backup_path: str | Path | None = None,
                 public_stream_configured: bool | None = None,
                 now: datetime | None = None) -> dict[str, Any]:
    """Build a sanitized readiness snapshot using existing engine subsystems."""
    checks: list[dict[str, str]] = [
        _check("control_api", "Control API", "pass",
               "Authenticated diagnostics endpoint responded.")
    ]
    try:
        with sqlite3.connect(store.database, timeout=5) as db:
            integrity = db.execute("PRAGMA quick_check").fetchone()[0]
            counts = {
                "tracks": db.execute("SELECT COUNT(*) FROM tracks WHERE enabled=1").fetchone()[0],
                "playlists": db.execute("SELECT COUNT(*) FROM playlists").fetchone()[0],
                "programmes": db.execute("SELECT COUNT(*) FROM programmes WHERE enabled=1").fetchone()[0],
                "news": db.execute("SELECT COUNT(*) FROM news WHERE enabled=1").fetchone()[0],
            }
        if integrity != "ok":
            checks.append(_check("automation_database", "Automation database", "fail",
                                 "SQLite integrity check did not return ok."))
        elif counts["tracks"] == 0:
            checks.append(_check("automation_database", "Automation database", "warn",
                                 "Database is readable, but there are no enabled tracks."))
        else:
            checks.append(_check("automation_database", "Automation database", "pass",
                                 f"SQLite integrity is ok; {counts['tracks']} enabled tracks, "
                                 f"{counts['playlists']} playlists, {counts['programmes']} programmes, "
                                 f"{counts['news']} news items."))
    except Exception as exc:
        counts = {"tracks": 0, "playlists": 0, "programmes": 0, "news": 0}
        checks.append(_check("automation_database", "Automation database", "fail",
                             f"Database check failed ({type(exc).__name__})."))

    try:
        library = store.validate_library()
        missing = len(library.get("missing_or_empty", []))
        invalid = len(library.get("invalid", []))
        if missing or invalid:
            checks.append(_check("media_library", "Media library", "fail",
                                 f"{missing} missing/empty and {invalid} invalid media entries."))
        elif counts["tracks"] == 0:
            checks.append(_check("media_library", "Media library", "warn",
                                 "No enabled media entries are available to validate."))
        else:
            checks.append(_check("media_library", "Media library", "pass",
                                 f"Catalogued media paths passed file and extension checks ({counts['tracks']} enabled tracks)."))
    except Exception as exc:
        checks.append(_check("media_library", "Media library", "fail",
                             f"Media validation failed ({type(exc).__name__})."))

    runtime_file = Path(runtime_path or os.environ.get(
        "RF983_PLAYOUT_STATUS_FILE",
        str(Path(__file__).resolve().parent / "data" / "playout-status.json")))
    runtime = RuntimeStatus.read(runtime_file)
    runtime_state = runtime.get("state", "unknown")
    if runtime.get("stale") or runtime_state in {"offline", "unknown", "stopped", "error"}:
        checks.append(_check("playout_runtime", "Local playout runtime", "fail",
                             f"Runtime status is {runtime_state} or stale."))
    elif runtime_state == "playing":
        checks.append(_check("playout_runtime", "Local playout runtime", "pass",
                             "Fresh local runtime status reports playing; listener audio is not implied."))
    else:
        checks.append(_check("playout_runtime", "Local playout runtime", "warn",
                             f"Runtime is {runtime_state}; it is not currently confirmed playing."))

    monitor = read_report(monitor_path or os.environ.get("RF983_MONITOR_REPORT_FILE"))
    if not monitor.get("available"):
        checks.append(_check("independent_monitor", "Independent host monitor", "fail",
                             monitor.get("message", "Monitor report unavailable.")))
    elif monitor.get("state") == "healthy":
        checks.append(_check("independent_monitor", "Independent host monitor", "pass",
                             "Fresh monitor report has all required checks healthy."))
    else:
        checks.append(_check("independent_monitor", "Independent host monitor", "fail",
                             f"Monitor report state is {monitor.get('state', 'unknown')}."))

    watchdog_file = Path(watchdog_path or os.environ.get(
        "RF983_WATCHDOG_STATUS_FILE", "/var/lib/rf983/watchdog-status.json"))
    watchdog = read_status(watchdog_file)
    if not watchdog.get("available"):
        checks.append(_check("public_stream_watchdog", "Public audio decode watchdog", "warn",
                             "No valid independent public-stream watchdog report is available."))
    elif watchdog.get("stale"):
        checks.append(_check("public_stream_watchdog", "Public audio decode watchdog", "fail",
                             "Independent watchdog status is stale; listener audio cannot be considered verified."))
    elif watchdog.get("state") == "healthy":
        checks.append(_check("public_stream_watchdog", "Public audio decode watchdog", "pass",
                             "Fresh independent watchdog status reports healthy audio decoding."))
    else:
        checks.append(_check("public_stream_watchdog", "Public audio decode watchdog", "fail",
                             f"Watchdog state is {watchdog.get('state', 'unknown')}."))

    # Check archive presence and freshness only; verify SHA-256 separately.
    media_backup_dir = Path(media_backup_path or os.environ.get(
        "RF983_MEDIA_BACKUP_DIR", "/var/backups/rf983/media"))
    try:
        archives = list(media_backup_dir.glob("rf983-media-*.tar"))
        if not archives:
            checks.append(_check("media_backup", "Media backup", "fail",
                                 "No media backup archive is available."))
        else:
            latest = max(archives, key=lambda item: item.stat().st_mtime)
            current_time = now or datetime.now(timezone.utc)
            age_seconds = max(0.0, current_time.timestamp() - latest.stat().st_mtime)
            age_hours = age_seconds / 3600
            if age_seconds > 8 * 24 * 60 * 60:
                checks.append(_check("media_backup", "Media backup", "fail",
                                     f"Latest media archive is {age_hours:.1f} hours old; weekly backup is overdue."))
            else:
                checks.append(_check("media_backup", "Media backup", "pass",
                                     f"Media archive is present and {age_hours:.1f} hours old; SHA-256 verification is separate."))
    except OSError as exc:
        checks.append(_check("media_backup", "Media backup", "fail",
                             f"Media backup storage could not be inspected ({type(exc).__name__})."))

    configured = (bool(os.environ.get("RF983_PUBLIC_STREAM_URL"))
                  if public_stream_configured is None else bool(public_stream_configured))
    if configured:
        checks.append(_check("public_stream_configuration", "Public stream configuration", "warn",
                             "A public listener URL is configured; this report did not connect to or decode it."))
    else:
        checks.append(_check("public_stream_configuration", "Public stream configuration", "fail",
                             "RF983_PUBLIC_STREAM_URL is not configured."))

    failures = sum(item["state"] == "fail" for item in checks)
    warnings = sum(item["state"] == "warn" for item in checks)
    state = "blocked" if failures else ("degraded" if warnings else "ready")
    return {
        "state": state,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "summary": {"checks": len(checks), "passed": len(checks) - failures - warnings,
                    "warnings": warnings, "failed": failures},
        "inventory": counts,
        "checks": checks,
        "limitations": [
            "A readiness snapshot is not proof of a live Icecast handshake or listener playback.",
            "A configured stream URL is not probed here; use the separate stream probe and audio decode watchdog.",
            "This endpoint does not test cloud uptime, listener capacity, long-duration stability, or 24/7 operation.",
        ],
    }
