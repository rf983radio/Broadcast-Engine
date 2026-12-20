#!/usr/bin/env python3
"""Decode a bounded sample of the public RF983 stream with FFmpeg.

Unlike HTTP byte checks, this verifies that the listener response contains an
audio stream FFmpeg can decode for the requested sample window. It is not a
continuous monitor or a listener-capacity benchmark.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit


def _progress_seconds(output: str) -> float:
    """Read FFmpeg's machine-readable out_time_us progress field."""
    values: list[int] = []
    for line in output.splitlines():
        key, separator, value = line.partition("=")
        if separator and key == "out_time_us":
            try:
                values.append(int(value))
            except ValueError:
                continue
    return max(values, default=0) / 1_000_000


def probe_stream(
    url: str,
    duration: float = 20,
    timeout: float = 45,
    *,
    ffmpeg: str | None = None,
    runner: Callable = subprocess.run,
) -> dict:
    """Decode one HTTP(S) stream sample; never include the URL in the report."""
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("stream URL must be an absolute HTTP or HTTPS URL")
    if parsed.username or parsed.password:
        raise ValueError("stream URL must not contain embedded credentials")
    if parsed.fragment:
        raise ValueError("stream URL must not contain a fragment")
    if not 1 <= duration <= 3600:
        raise ValueError("duration must be between 1 and 3600 seconds")
    if timeout <= duration or timeout > 7200:
        raise ValueError("timeout must be greater than duration and no more than 7200 seconds")

    executable = ffmpeg or shutil.which("ffmpeg")
    if not executable:
        raise FileNotFoundError("ffmpeg executable was not found on PATH")

    command = [
        executable, "-hide_banner", "-loglevel", "error", "-nostdin",
        "-rw_timeout", str(int(timeout * 1_000_000)),
        "-i", url, "-t", str(duration), "-map", "0:a:0", "-vn",
        "-progress", "pipe:1", "-nostats", "-f", "null", "-",
    ]
    started = time.monotonic()
    try:
        result = runner(
            command, capture_output=True, text=True, timeout=timeout + 5,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError("FFmpeg did not complete within the probe timeout") from exc
    elapsed = max(time.monotonic() - started, 0.0)
    decoded = _progress_seconds(result.stdout or "")
    if result.returncode != 0:
        raise RuntimeError(f"FFmpeg audio decode failed (exit {result.returncode})")
    if decoded < duration * 0.90:
        raise RuntimeError(
            f"stream ended or stalled before the decode window "
            f"({decoded:.2f}s of {duration:.2f}s)"
        )

    return {
        "ok": True,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "duration_requested_seconds": duration,
        "duration_decoded_seconds": round(decoded, 3),
        "elapsed_seconds": round(elapsed, 3),
        "decoder": Path(executable).name,
        "audio_decoded": True,
        "connections": 1,
    }


def _write_report(path: str, report: dict) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.environ.get("STREAM_URL", ""))
    parser.add_argument("--duration", type=float, default=20)
    parser.add_argument("--timeout", type=float, default=45)
    parser.add_argument("--ffmpeg", help="FFmpeg executable path (default: PATH lookup)")
    parser.add_argument("--report", help="optional private JSON report path")
    args = parser.parse_args()
    if not args.url:
        print("FAIL: provide --url or set STREAM_URL", file=sys.stderr)
        return 2
    try:
        report = probe_stream(
            args.url, args.duration, args.timeout, ffmpeg=args.ffmpeg
        )
    except (OSError, ValueError, RuntimeError, TimeoutError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    rendered = json.dumps(report, indent=2)
    print(rendered)
    if args.report:
        try:
            _write_report(args.report, report)
        except OSError:
            print("FAIL: could not write report", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
