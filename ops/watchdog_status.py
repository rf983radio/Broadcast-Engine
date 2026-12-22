"""Read and validate the local public-stream watchdog status snapshot."""
from __future__ import annotations

import json
import os
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path


DEFAULT_STATUS_PATH = "/var/lib/rf983/watchdog-status.json"
DEFAULT_MAX_AGE = 120
MAX_STATUS_BYTES = 64 * 1024


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def _safe_failure() -> dict:
    return {
        "available": False,
        "stale": True,
        "state": "unknown",
        "service": None,
        "checks": 0,
        "age_seconds": None,
        "last_probe": {},
    }


def read_status(
    path: str | Path | None = None,
    *,
    now: datetime | None = None,
    max_age_seconds: int | None = None,
) -> dict:
    """Return a normalized status; malformed, unsafe or stale evidence fails closed.

    The snapshot is local evidence, not proof that a public listener can be
    reached from every network. Its writer is the independent stream watchdog.
    """
    target = Path(path or os.environ.get("RF983_WATCHDOG_STATUS_FILE", DEFAULT_STATUS_PATH))
    if not target.is_absolute():
        return _safe_failure()
    try:
        for component in (target, *target.parents):
            if component.is_symlink():
                return _safe_failure()
        info = target.stat(follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            return _safe_failure()
        if os.name == "posix" and stat.S_IMODE(info.st_mode) & 0o077:
            return _safe_failure()
        if info.st_size <= 0 or info.st_size > MAX_STATUS_BYTES:
            return _safe_failure()
        raw = target.read_text(encoding="utf-8")
        payload = json.loads(raw)
    except (OSError, UnicodeError, ValueError, TypeError):
        return _safe_failure()

    if not isinstance(payload, dict) or payload.get("service") != "rf983-stream-watchdog":
        return _safe_failure()
    updated = _parse_time(payload.get("updated_at"))
    checked = _parse_time(payload.get("last_checked_at"))
    if updated is None or checked is None:
        return _safe_failure()
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        return _safe_failure()
    current = current.astimezone(timezone.utc)
    age = (current - updated).total_seconds()
    checked_age = (current - checked).total_seconds()
    if age < -30 or checked_age < -30:
        return _safe_failure()
    if max_age_seconds is None:
        raw_age = os.environ.get("RF983_WATCHDOG_STATUS_MAX_AGE", str(DEFAULT_MAX_AGE))
        try:
            max_age_seconds = int(raw_age)
        except (TypeError, ValueError):
            return _safe_failure()
    if isinstance(max_age_seconds, bool) or not isinstance(max_age_seconds, int) or not 15 <= max_age_seconds <= 3600:
        return _safe_failure()

    checks = payload.get("checks")
    state = payload.get("state")
    probe = payload.get("last_probe")
    if isinstance(checks, bool) or not isinstance(checks, int) or checks < 0:
        return _safe_failure()
    if state not in {"starting", "healthy", "degraded", "offline", "recovering", "stopped"}:
        return _safe_failure()
    if not isinstance(probe, dict):
        probe = {}
    safe_probe = {
        "ok": probe.get("ok") is True,
        "audio_decoded": probe.get("audio_decoded") is True,
        "silence_checked": probe.get("silence_checked") is True,
        "decoded_seconds": probe.get("decoded_seconds")
        if isinstance(probe.get("decoded_seconds"), (int, float))
        and not isinstance(probe.get("decoded_seconds"), bool)
        and 0 < probe.get("decoded_seconds") <= 120 else 0,
    }
    stale = age > max_age_seconds or checked_age > max_age_seconds
    return {
        "available": True,
        "stale": stale,
        "state": state,
        "service": "rf983-stream-watchdog",
        "checks": checks,
        "age_seconds": round(max(0.0, age), 1),
        "last_probe": safe_probe,
    }
