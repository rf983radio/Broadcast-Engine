"""Atomic, credential-free status snapshots for the single RF983 playout process."""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

STATES = {"starting", "connected", "buffering", "playing", "idle", "degraded", "stopped"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class RuntimeStatus:
    """Write a small status file atomically so readers never see partial JSON."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.sequence = 0

    def update(self, state: str, *, publisher_pid: int | None = None,
               current_item: dict[str, Any] | None = None,
               last_error: str | None = None) -> dict[str, Any]:
        if state not in STATES:
            raise ValueError("unsupported runtime state")
        if publisher_pid is not None and (isinstance(publisher_pid, bool) or not isinstance(publisher_pid, int) or publisher_pid <= 0):
            raise ValueError("publisher_pid must be a positive integer or null")
        if current_item is not None:
            if not isinstance(current_item, dict) or set(current_item) - {"id", "kind", "title"}:
                raise ValueError("current_item may contain only id, kind and title")
            if not all(isinstance(v, str) for v in current_item.values()):
                raise ValueError("current_item values must be strings")
        self.sequence += 1
        payload = {
            "service": "rf983-playout",
            "state": state,
            "updated_at": utc_now(),
            "sequence": self.sequence,
            "publisher_pid": publisher_pid,
            "current_item": current_item,
            "last_error": last_error[:200] if isinstance(last_error, str) else None,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".runtime-status-", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
        return payload


def read_status(path: str | Path) -> dict[str, Any]:
    """Return a safe offline snapshot when no playout process has written status."""
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(value, dict) or value.get("service") != "rf983-playout" or value.get("state") not in STATES:
            raise ValueError("invalid status snapshot")
        return value
    except FileNotFoundError:
        return {"service": "rf983-playout", "state": "offline", "updated_at": None,
                "sequence": 0, "publisher_pid": None, "current_item": None, "last_error": None}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return {"service": "rf983-playout", "state": "unknown", "updated_at": None,
                "sequence": 0, "publisher_pid": None, "current_item": None,
                "last_error": "status snapshot unavailable"}
