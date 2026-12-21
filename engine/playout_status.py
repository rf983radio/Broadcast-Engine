"""Atomic, credential-free runtime status for the RF983 playout process."""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

STATES = {"starting", "connecting", "idle", "playing", "recovering", "stopped", "error"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class RuntimeStatus:
    """Publish a small status document with atomic replacement.

    The file contains no source URL, credentials, media paths, or exception
    messages. Readers never observe a partially written JSON document.
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def update(self, state: str, *, item_id: str | None = None,
               title: str | None = None, kind: str | None = None,
               decision_reason: str | None = None,
               artist: str | None = None, language: str | None = None,
               programme: str | None = None, started_at: str | None = None,
               error: str | None = None, restart_count: int = 0,
               audio_level_dbfs: float | None = None, silence_seconds: float = 0.0,
               audio_warning: bool = False, peak_dbfs: float | None = None,
               clipped_samples: int = 0, clipping_ratio: float = 0.0,
               clipping_seconds: float = 0.0, clipping_warning: bool = False) -> dict:
        if state not in STATES:
            raise ValueError("unsupported playout state")
        if restart_count < 0:
            raise ValueError("restart_count cannot be negative")
        if decision_reason is not None and (
                not isinstance(decision_reason, str) or len(decision_reason) > 160
                or any(ord(char) < 32 for char in decision_reason)):
            raise ValueError("decision_reason must be safe text of at most 160 characters")
        value = {
            "state": state,
            "pid": os.getpid(),
            "updated_at": utc_now(),
            "item_id": item_id,
            "title": title,
            "kind": kind,
            "decision_reason": decision_reason,
            "artist": artist,
            "language": language,
            "programme": programme,
            "started_at": started_at,
            "error": error,
            "restart_count": restart_count,
            "audio_level_dbfs": audio_level_dbfs,
            "silence_seconds": max(0.0, float(silence_seconds)),
            "audio_warning": bool(audio_warning),
            "peak_dbfs": peak_dbfs,
            "clipped_samples": max(0, int(clipped_samples)),
            "clipping_ratio": max(0.0, float(clipping_ratio)),
            "clipping_seconds": max(0.0, float(clipping_seconds)),
            "clipping_warning": bool(clipping_warning),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=f".{self.path.name}.", dir=self.path.parent)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(value, handle, ensure_ascii=False, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
        return value

    @staticmethod
    def read(path: str | Path, stale_after_seconds: int = 30, *,
             now: datetime | None = None, max_bytes: int = 64_000) -> dict:
        if stale_after_seconds < 1 or max_bytes < 1:
            raise ValueError("stale_after_seconds and max_bytes must be positive")
        target = Path(path)
        try:
            if target.stat().st_size > max_bytes:
                raise ValueError("runtime status exceeds the safe read limit")
            value = json.loads(target.read_text(encoding="utf-8"))
            if not isinstance(value, dict) or value.get("state") not in STATES:
                raise ValueError("invalid runtime status")
            stamp = value.get("updated_at")
            if not isinstance(stamp, str) or len(stamp) > 64:
                raise ValueError("runtime status timestamp is missing or invalid")
            updated = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            if updated.tzinfo is None:
                raise ValueError("runtime status timestamp must be timezone-aware")
            current = now or datetime.now(timezone.utc)
            if current.tzinfo is None:
                raise ValueError("now must be timezone-aware")
            age = (current.astimezone(timezone.utc) - updated.astimezone(timezone.utc)).total_seconds()
            if age < -60:
                raise ValueError("runtime status timestamp is in the future")
            age = max(0.0, age)
            return {**value, "stale": age > stale_after_seconds, "age_seconds": round(age, 1)}
        except FileNotFoundError:
            return {"state": "offline", "stale": True, "age_seconds": None}
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            return {"state": "unknown", "stale": True, "age_seconds": None}
