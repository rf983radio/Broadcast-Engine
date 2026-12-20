#!/usr/bin/env python3
"""Collect one privacy-preserving aggregate listener sample from local Icecast."""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
from listener_intelligence import collect_once, ListenerStore


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", action="store_true", help="print the last 24 hours instead of collecting")
    parser.add_argument("--hours", type=int, default=24)
    args = parser.parse_args()
    try:
        result = (ListenerStore().summary(hours=args.hours) if args.summary else collect_once())
    except (ValueError, RuntimeError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True))
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
