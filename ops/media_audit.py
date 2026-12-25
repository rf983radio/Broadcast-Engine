#!/usr/bin/env python3
"""Audit media files with ffprobe and a full ffmpeg decode pass."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import shutil
import subprocess
import sys
from pathlib import Path

EXTENSIONS = {".mp3", ".ogg", ".opus", ".flac", ".wav", ".m4a", ".aac"}


def inspect_file(path: Path, root: Path, timeout: int = 180) -> dict:
    result = {"path": str(path.relative_to(root)), "ok": False, "duration_seconds": None,
              "codec": None, "sample_rate": None, "channels": None,
              "bit_rate": None, "error": None}
    try:
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a:0",
             "-show_entries", "stream=codec_name,sample_rate,channels,bit_rate:format=duration,bit_rate",
             "-of", "json", str(path)],
            capture_output=True, text=True, timeout=timeout, check=False
        )
        if probe.returncode != 0:
            raise ValueError((probe.stderr or "ffprobe failed").strip()[:500])
        metadata = json.loads(probe.stdout or "{}")
        streams = metadata.get("streams") or []
        if not streams:
            raise ValueError("no audio stream detected")
        media_format = metadata.get("format") or {}
        duration = float(media_format.get("duration", 0))
        if duration <= 0:
            raise ValueError("audio duration is missing or zero")
        decode = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(path),
             "-map", "0:a:0", "-f", "null", "-"],
            capture_output=True, text=True, timeout=timeout, check=False
        )
        if decode.returncode != 0:
            raise ValueError((decode.stderr or "ffmpeg decode failed").strip()[:500])
        stream = streams[0]
        raw_rate = stream.get("bit_rate") or media_format.get("bit_rate")
        bit_rate = int(raw_rate) if raw_rate is not None else None
        result.update(ok=True, duration_seconds=round(duration, 3),
                      codec=stream.get("codec_name"),
                      sample_rate=int(stream["sample_rate"]) if stream.get("sample_rate") else None,
                      channels=stream.get("channels"), bit_rate=bit_rate)
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError, subprocess.TimeoutExpired) as exc:
        result["error"] = str(exc)[:500]
    return result


def audit_library(media_root: Path, timeout: int = 180) -> dict:
    if media_root.is_symlink():
        raise ValueError("media root must not be a symlink")
    root = media_root.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"media root does not exist: {root}")
    files = sorted(p for p in root.rglob("*") if p.suffix.lower() in EXTENSIONS)
    results = []
    for path in files:
        relative = str(path.relative_to(root))
        if path.is_symlink():
            results.append({"path": relative, "ok": False,
                            "duration_seconds": None, "codec": None, "sample_rate": None,
                            "channels": None, "bit_rate": None,
                            "error": "symlinked media files are not permitted"})
            continue
        if not path.is_file():
            results.append({"path": relative, "ok": False,
                            "duration_seconds": None, "codec": None, "sample_rate": None,
                            "channels": None, "bit_rate": None,
                            "error": "media path is not a regular file"})
            continue
        results.append(inspect_file(path, root, timeout))
    return {"generated_at": datetime.now(timezone.utc).isoformat(),
            "media_root": str(root), "total": len(results),
            "passed": sum(bool(x["ok"]) for x in results),
            "failed": sum(not x["ok"] for x in results), "files": results}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("media_root", nargs="?", default="engine/media")
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--json-out")
    args = parser.parse_args()
    if args.timeout < 1:
        parser.error("--timeout must be positive")
    if not shutil.which("ffprobe") or not shutil.which("ffmpeg"):
        print("Media audit requires both ffprobe and ffmpeg on PATH.", file=sys.stderr)
        return 2
    try:
        report = audit_library(Path(args.media_root), args.timeout)
    except OSError as exc:
        print(f"Media audit failed: {exc}", file=sys.stderr)
        return 2
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json_out:
        Path(args.json_out).write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
