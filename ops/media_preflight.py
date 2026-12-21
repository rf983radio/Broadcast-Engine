#!/usr/bin/env python3
"""Run an optional FFprobe media preflight over an audio library."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
from media_validation import AUDIO_EXTENSIONS, inspect_media


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("media_root", type=Path)
    parser.add_argument("--ffprobe", default="ffprobe")
    parser.add_argument("--timeout", type=float, default=8.0)
    parser.add_argument("--json", dest="json_output", action="store_true")
    args = parser.parse_args()
    try:
        root = args.media_root.resolve(strict=True)
        if not root.is_dir():
            raise ValueError("media_root must be a directory")
    except (OSError, ValueError):
        print("Media root is unavailable or is not a directory.", file=sys.stderr)
        return 2

    results = []
    for path in sorted(root.rglob("*")):
        if path.suffix.lower() not in AUDIO_EXTENSIONS:
            continue
        try:
            path.resolve(strict=True).relative_to(root)
        except (OSError, ValueError):
            results.append({"file": path.relative_to(root).as_posix(),
                            "ok": False, "state": "invalid",
                            "reason": "path_outside_or_missing"})
            continue
        result = inspect_media(path, ffprobe=args.ffprobe, timeout=args.timeout)
        results.append({"file": path.relative_to(root).as_posix(), **result})

    summary = {
        "files": len(results),
        "valid": sum(item["state"] == "valid" for item in results),
        "invalid": sum(item["state"] == "invalid" for item in results),
        "unavailable": sum(item["state"] == "unavailable" for item in results),
        "unsupported": sum(item["state"] == "unsupported" for item in results),
    }
    report = {"summary": summary, "items": results}
    if args.json_output:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for item in results:
            state = item["state"].upper()
            print(f"{state:11} {item['file']} ({item.get('reason', item.get('codec', 'ok'))})")
        print("Files: {files} | valid: {valid} | invalid: {invalid} | "
              "unavailable: {unavailable}".format(**summary))
    if summary["unavailable"]:
        return 2
    return 1 if summary["invalid"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
