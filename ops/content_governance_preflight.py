#!/usr/bin/env python3
"""Fail-closed, read-only release preflight for Part 5 content approvals."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from content_governance import ContentGovernanceStore


def run_preflight(database: str | Path, media_root: str | Path,
                  territory: str = "IN", at: str | None = None) -> dict:
    database_path, media_path = Path(database), Path(media_root)
    if not database_path.is_file():
        return {"ok": False, "error": "automation_database_missing"}
    if not media_path.is_dir():
        return {"ok": False, "error": "media_root_unavailable"}
    try:
        report = ContentGovernanceStore(
            database_path, media_path, initialize_schema=False
        ).audit_catalogue(territory=territory, at=at)
    except Exception as exc:
        return {"ok": False, "error": "content_governance_preflight_unavailable",
                "exception_type": type(exc).__name__}
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, help="Part 4 automation SQLite database")
    parser.add_argument("--media-root", required=True, help="Part 4 media root")
    parser.add_argument("--territory", default="IN")
    parser.add_argument("--at", help="Optional timezone-aware ISO timestamp for controlled tests")
    args = parser.parse_args()
    result = run_preflight(args.database, args.media_root, args.territory, args.at)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
