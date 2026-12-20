#!/usr/bin/env python3
"""Check whether RF983 playout has a fresh, healthy status heartbeat."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
from runtime_status import read_status


def evaluate(snapshot: dict, max_age: float, now: datetime | None = None) -> tuple[bool, str]:
    if snapshot.get("state") not in {"connected", "buffering", "playing", "idle"}:
        return False, f"unhealthy state: {snapshot.get('state', 'unknown')}"
    try:
        updated = datetime.fromisoformat(snapshot["updated_at"])
        if updated.tzinfo is None:
            raise ValueError("timestamp has no timezone")
    except (KeyError, TypeError, ValueError):
        return False, "missing or invalid heartbeat timestamp"
    age = ((now or datetime.now(timezone.utc)) - updated.astimezone(timezone.utc)).total_seconds()
    if age < -30:
        return False, "heartbeat timestamp is unexpectedly in the future"
    if age > max_age:
        return False, f"stale heartbeat: {age:.1f}s old"
    return True, f"healthy state={snapshot['state']} heartbeat_age={max(0, age):.1f}s"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--status-file", default="/var/lib/rf983/runtime-status.json")
    parser.add_argument("--max-age", type=float, default=20.0)
    args = parser.parse_args()
    if args.max_age <= 0:
        parser.error("--max-age must be positive")
    snapshot = read_status(Path(args.status_file))
    healthy, message = evaluate(snapshot, args.max_age)
    print(json.dumps({"ok": healthy, "message": message, "status": snapshot}, ensure_ascii=False))
    return 0 if healthy else 1


if __name__ == "__main__":
    raise SystemExit(main())
