"""Atomic public-safe live playout status."""
import json, os, tempfile
from datetime import datetime, timezone
from pathlib import Path

VALID = {"offline", "connecting", "buffering", "on_air", "retrying"}
def write_live_status(path, status, *, title=None, kind=None, scheduled_item_id=None, started_at=None, error=None):
    if status not in VALID: raise ValueError("invalid live status")
    payload = {"schema_version": 1, "status": status,
        "title": title[:200] if isinstance(title, str) else None,
        "kind": kind if kind in {"music", "news", "fallback"} else None,
        "scheduled_item_id": scheduled_item_id[:128] if isinstance(scheduled_item_id, str) else None,
        "started_at": started_at, "updated_at": datetime.now(timezone.utc).isoformat(),
        "error": error[:120] if isinstance(error, str) else None}
    target = Path(path); target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False); f.write("\n"); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, target)
    except Exception:
        try: os.unlink(tmp)
        except OSError: pass
        raise
    return payload

def read_live_status(path):
    offline = {"schema_version": 1, "status": "offline", "title": None, "kind": None,
        "scheduled_item_id": None, "started_at": None, "updated_at": None, "error": None}
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(value, dict) or value.get("schema_version") != 1 or value.get("status") not in VALID:
            return offline
        updated = datetime.fromisoformat(value["updated_at"])
        age = (datetime.now(timezone.utc) - updated.astimezone(timezone.utc)).total_seconds()
        if updated.tzinfo is None or age < -5 or age > 30: return offline
        return {key: value.get(key) for key in offline}
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        return offline
