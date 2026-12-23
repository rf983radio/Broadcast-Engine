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





def _read_snapshot_portable(target: Path) -> dict:
    """Conservative local-development fallback where dir_fd/O_NOFOLLOW is absent."""
    for component in (target, *target.parents):
        if component.is_symlink() or (
            hasattr(component, "is_junction") and component.is_junction()
        ):
            raise ValueError("watchdog status path must not contain links")
    before_path = target.stat(follow_symlinks=False)
    if not stat.S_ISREG(before_path.st_mode) or before_path.st_nlink != 1:
        raise ValueError("watchdog status must be a single-link regular file")
    if before_path.st_size <= 0 or before_path.st_size > MAX_STATUS_BYTES:
        raise ValueError("watchdog status size is outside policy")
    with target.open("rb") as handle:
        before_fd = os.fstat(handle.fileno())
        if (before_fd.st_dev, before_fd.st_ino) != (before_path.st_dev, before_path.st_ino):
            raise ValueError("watchdog status changed before opening")
        raw = handle.read(MAX_STATUS_BYTES + 1)
        after_fd = os.fstat(handle.fileno())
    after_path = target.stat(follow_symlinks=False)
    identity = lambda item: (
        item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns,
        item.st_ctime_ns, item.st_nlink,
    )
    if (len(raw) > MAX_STATUS_BYTES or len(raw) != before_path.st_size
            or identity(before_path) != identity(before_fd)
            or identity(before_fd) != identity(after_fd)
            or identity(after_fd) != identity(after_path)):
        raise ValueError("watchdog status changed while being read")
    payload = json.loads(raw.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("watchdog status root must be an object")
    return payload


def _read_snapshot(target: Path) -> dict:
    """Read a private snapshot without following links where the platform allows.

    Opening each path component relative to the already-open parent prevents a
    concurrent symlink swap from redirecting the evidence read. The final file
    is read through one descriptor and checked again after the bounded read.
    """
    if not target.is_absolute() or not target.name or ".." in target.parts:
        raise ValueError("watchdog status path is invalid")
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
        return _read_snapshot_portable(target)

    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    file_flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
    directory_fd = os.open("/", directory_flags)
    try:
        for component in target.parts[1:-1]:
            if component in {"", ".", ".."}:
                raise ValueError("watchdog status path contains an unsafe component")
            next_fd = os.open(component, directory_flags, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = next_fd

        descriptor = os.open(target.name, file_flags, dir_fd=directory_fd)
        try:
            before = os.fstat(descriptor)
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                raise ValueError("watchdog status must be a single-link regular file")
            if stat.S_IMODE(before.st_mode) & 0o077:
                raise PermissionError("watchdog status permissions are too broad")
            if before.st_size <= 0 or before.st_size > MAX_STATUS_BYTES:
                raise ValueError("watchdog status size is outside policy")

            chunks = []
            total = 0
            while total <= MAX_STATUS_BYTES:
                chunk = os.read(descriptor, min(8192, MAX_STATUS_BYTES + 1 - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
            raw = b"".join(chunks)
            after = os.fstat(descriptor)
            before_state = (
                before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns,
                before.st_ctime_ns, before.st_nlink,
            )
            after_state = (
                after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns,
                after.st_ctime_ns, after.st_nlink,
            )
            if (total > MAX_STATUS_BYTES or total != before.st_size
                    or before_state != after_state):
                raise ValueError("watchdog status changed while being read")
        finally:
            os.close(descriptor)
    finally:
        os.close(directory_fd)

    payload = json.loads(raw.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("watchdog status root must be an object")
    return payload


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
        payload = _read_snapshot(target)
    except (OSError, UnicodeError, ValueError, TypeError, json.JSONDecodeError):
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
