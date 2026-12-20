"""Read-only freshness inventory for RF983 local state and media backups.

This reports file presence, age and basic filesystem safety only. It does not
verify archive contents; use media_backup.py verify and the isolated recovery
drill for integrity and restore evidence.
"""
from __future__ import annotations

import math
import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

STATE_PATTERN = re.compile(r"^rf983-backup-\\d{8}T\\d{12}Z\\.zip$")
MEDIA_PATTERN = re.compile(r"^rf983-media-\d{8}T\d{12}Z\.tar$")


def _utc(value: datetime | None) -> datetime:
    current = value or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("current time must be timezone-aware")
    return current.astimezone(timezone.utc)


def _inventory(kind: str, directory: Path, pattern: re.Pattern[str],
               max_age_hours: float, now: datetime) -> dict[str, Any]:
    result: dict[str, Any] = {
        "kind": kind, "status": "missing", "available": False,
        "checked_at": now.isoformat(), "created_at": None,
        "age_seconds": None, "size_bytes": None, "integrity": "not_checked",
        "detail": "No backup file was found.",
    }
    if isinstance(max_age_hours, bool) or not isinstance(max_age_hours, (int, float)):
        result.update(status="invalid", detail="Backup freshness threshold is invalid.")
        return result
    if not math.isfinite(float(max_age_hours)) or not 0.1 <= float(max_age_hours) <= 720:
        result.update(status="invalid", detail="Backup freshness threshold is outside the allowed range.")
        return result
    try:
        if directory.is_symlink():
            result.update(status="invalid", detail="Backup directory must not be a symbolic link.")
            return result
        if not directory.exists():
            return result
        if not directory.is_dir():
            result.update(status="invalid", detail="Backup location is not a directory.")
            return result
        candidates = []
        with os.scandir(directory) as entries:
            for entry in entries:
                if not pattern.fullmatch(entry.name):
                    continue
                if entry.is_symlink():
                    continue
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISREG(info.st_mode):
                    candidates.append((info.st_mtime, entry.name, info))
        if not candidates:
            return result
        modified, _name, info = max(candidates, key=lambda item: (item[0], item[1]))
        stamp = datetime.fromtimestamp(modified, timezone.utc)
        age = (now - stamp).total_seconds()
        if age < -60:
            result.update(status="invalid", detail="Newest backup timestamp is in the future.")
            return result
        age = max(0.0, age)
        fresh = age <= float(max_age_hours) * 3600
        result.update(
            status="fresh" if fresh else "stale", available=True,
            created_at=stamp.isoformat(), age_seconds=round(age),
            size_bytes=info.st_size,
            detail=("Newest backup is within the configured freshness window."
                    if fresh else "Newest backup is older than the configured freshness window."),
        )
        return result
    except OSError:
        result.update(status="unavailable", detail="Backup location could not be inspected.")
        return result


def read_backup_status(*, state_dir: str | Path | None = None,
                       media_dir: str | Path | None = None,
                       state_max_age_hours: float | None = None,
                       media_max_age_hours: float | None = None,
                       now: datetime | None = None) -> dict[str, Any]:
    """Return redacted freshness status for both local backup classes."""
    current = _utc(now)
    state_path = Path(state_dir if state_dir is not None else
                      os.environ.get("RF983_BACKUP_DIR", "/var/backups/rf983"))
    media_path = Path(media_dir if media_dir is not None else
                      os.environ.get("RF983_MEDIA_BACKUP_DIR", "/var/backups/rf983/media"))
    try:
        state_age = (float(state_max_age_hours) if state_max_age_hours is not None
                     else float(os.environ.get("RF983_STATE_BACKUP_MAX_AGE_HOURS", "36")))
    except (TypeError, ValueError):
        state_age = float("nan")
    try:
        media_age = (float(media_max_age_hours) if media_max_age_hours is not None
                     else float(os.environ.get("RF983_MEDIA_BACKUP_MAX_AGE_HOURS", "192")))
    except (TypeError, ValueError):
        media_age = float("nan")

    items = [
        _inventory("engine_state", state_path, STATE_PATTERN, state_age, current),
        _inventory("media_library", media_path, MEDIA_PATTERN, media_age, current),
    ]
    failed = sum(item["status"] != "fresh" for item in items)
    return {
        "schema_version": 1,
        "checked_at": current.isoformat(),
        "state": "healthy" if failed == 0 else "degraded",
        "summary": {"fresh": 2 - failed, "attention": failed, "total": 2},
        "items": items,
        "limitations": [
            "Freshness and file presence do not prove archive integrity.",
            "Media archive verification and isolated restore remain separate explicit operations.",
            "These are local backups; this report does not prove off-host disaster recovery.",
        ],
    }
