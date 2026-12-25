#!/usr/bin/env python3
"""Exercise a real FFmpeg MP3 encode and ffprobe decode without touching the radio."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable


def run_smoke(
    *,
    ffmpeg: str | None = None,
    ffprobe: str | None = None,
    run: Callable = subprocess.run,
    temp_directory: Callable = tempfile.TemporaryDirectory,
) -> dict:
    """Encode a synthetic tone, then independently inspect the generated MP3."""
    encoder = ffmpeg or shutil.which("ffmpeg")
    probe = ffprobe or shutil.which("ffprobe")
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    if not encoder:
        add("ffmpeg_available", False, "FFmpeg executable was not found")
    else:
        add("ffmpeg_available", True, "FFmpeg executable was found")
    if not probe:
        add("ffprobe_available", False, "ffprobe executable was not found")
    else:
        add("ffprobe_available", True, "ffprobe executable was found")

    if not encoder or not probe:
        return _report(checks)

    try:
        with temp_directory(prefix="rf983-audio-smoke-") as temporary:
            output = Path(temporary) / "roundtrip.mp3"
            encoded = run(
                [
                    encoder, "-nostdin", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i",
                    "sine=frequency=1000:sample_rate=44100", "-t", "1",
                    "-ac", "2", "-c:a", "libmp3lame", "-b:a", "128k",
                    "-y", str(output),
                ],
                capture_output=True, text=True, timeout=20, check=False,
            )
            encode_ok = encoded.returncode == 0 and output.is_file() and output.stat().st_size > 0
            add(
                "mp3_encode_roundtrip",
                encode_ok,
                "FFmpeg generated a non-empty MP3 using libmp3lame"
                if encode_ok else "FFmpeg could not generate a non-empty MP3",
            )
            if not encode_ok:
                return _report(checks)

            inspected = run(
                [
                    probe, "-v", "error", "-select_streams", "a:0",
                    "-show_entries", "stream=codec_name,sample_rate,channels",
                    "-of", "json", str(output),
                ],
                capture_output=True, text=True, timeout=15, check=False,
            )
            try:
                payload = json.loads(inspected.stdout or "")
                streams = payload.get("streams") if isinstance(payload, dict) else None
                stream = streams[0] if isinstance(streams, list) and streams else {}
                valid = (
                    inspected.returncode == 0
                    and isinstance(stream, dict)
                    and stream.get("codec_name") == "mp3"
                    and stream.get("sample_rate") == "44100"
                    and stream.get("channels") == 2
                )
            except (TypeError, ValueError, IndexError):
                valid = False
            add(
                "ffprobe_mp3_decode",
                valid,
                "ffprobe confirmed MP3, 44100 Hz, stereo audio"
                if valid else "ffprobe did not confirm the expected MP3 audio stream",
            )
    except (OSError, subprocess.SubprocessError, TimeoutError):
        add("audio_toolchain_execution", False,
            "audio toolchain smoke test could not complete")

    return _report(checks)


def _report(checks: list[dict]) -> dict:
    failed = sum(not item["ok"] for item in checks)
    return {
        "ok": failed == 0,
        "decision": "GO" if failed == 0 else "NO_GO",
        "summary": {"passed": len(checks) - failed, "failed": failed, "total": len(checks)},
        "checks": checks,
        "scope": "local synthetic FFmpeg MP3 encode and ffprobe inspection only",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    args = parser.parse_args()
    report = run_smoke()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for item in report["checks"]:
            print(f"[{'PASS' if item['ok'] else 'FAIL'}] {item['name']}: {item['detail']}")
        print(f"Decision: {report['decision']}")
        print(report["scope"])
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
