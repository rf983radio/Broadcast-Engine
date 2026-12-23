#!/usr/bin/env python3
"""Validate an operator-prepared RF983 Malayalam bulletin package.

This local command does not fetch news, create scripts, synthesise speech,
approve stories, or schedule playback. It reports whether the supplied package
passes the Part 5 and Part 7 release checks.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from content_governance import ContentGovernanceStore
from newsroom_pipeline import BulletinError, validate_bulletin_package, validation_to_json


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, help="Part 5 SQLite database")
    parser.add_argument("--media-root", required=True, help="Configured RF983 media root")
    parser.add_argument("--package", required=True, help="Path to operator-prepared JSON package")
    parser.add_argument("--at", help="Optional timezone-aware validation timestamp (for controlled tests)")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        package_path = Path(args.package)
        package = json.loads(package_path.read_text(encoding="utf-8"))
        store = ContentGovernanceStore(args.database, args.media_root, initialize_schema=False)
        result = validate_bulletin_package(store, args.media_root, package, at=args.at)
    except (OSError, json.JSONDecodeError, BulletinError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__, "message": str(exc)},
                         ensure_ascii=False, indent=2), file=sys.stderr)
        return 1
    print(validation_to_json(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
