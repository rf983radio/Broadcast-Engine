#!/usr/bin/env python3
"""Decode a bounded sample of the public RF983 stream with FFmpeg.

Unlike HTTP byte checks, this verifies that the listener response contains an
audio stream FFmpeg can decode for the requested sample window. It is not a
continuous monitor or a listener-capacity benchmark.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from stream_identity import endpoint_fingerprint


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


def _silence_metrics(stderr: str, duration: float) -> dict:
    """Summarise FFmpeg silencedetect events, including silence at end of sample."""
    starts: list[float] = []
    intervals: list[float] = []
    for line in stderr.splitlines():
        start = re.search(r"silence_start:\s*([0-9]+(?:\.[0-9]+)?)", line)
        end = re.search(
            r"silence_end:\s*([0-9]+(?:\.[0-9]+)?)\s*\|\s*silence_duration:\s*([0-9]+(?:\.[0-9]+)?)",
            line,
        )
        if start:
            starts.append(float(start.group(1)))
        if end and starts:
            starts.pop(0)
            measured = float(end.group(2))
            intervals.append(min(duration, max(0.0, measured)))
    intervals.extend(max(0.0, duration - max(0.0, began)) for began in starts)
    total = min(duration, sum(intervals))
    return {
        "silence_seconds": round(total, 3),
        "max_silence_seconds": round(max(intervals, default=0.0), 3),
        "silence_intervals": len(intervals),
    }


def probe_stream(
    url: str,
    duration: float = 20,
    timeout: float = 45,
    *,
    ffmpeg: str | None = None,
    runner: Callable = subprocess.run,
    max_silence_seconds: float = 3.0,
) -> dict:
    """Decode one HTTP(S) stream sample; never include the URL in the report."""
    if not isinstance(url, str) or not url.strip():
        raise ValueError("public stream URL must be a non-empty HTTPS URL")
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("public stream URL must be an absolute HTTPS URL")
    if parsed.username or parsed.password:
        raise ValueError("stream URL must not contain embedded credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("stream URL must not contain a query string or fragment")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("stream URL contains an invalid port") from exc
    if port not in (None, 443):
        raise ValueError("public stream URL must use standard HTTPS port 443")
    if (isinstance(duration, bool) or not isinstance(duration, (int, float))
            or not math.isfinite(duration) or not 1 <= duration <= 86400):
        raise ValueError("duration must be finite and between 1 and 86400 seconds")
    if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout) or timeout <= duration or timeout > 90000):
        raise ValueError("timeout must be finite, greater than duration and no more than 90000 seconds")
    if (isinstance(max_silence_seconds, bool)
            or not isinstance(max_silence_seconds, (int, float))
            or not math.isfinite(max_silence_seconds)
            or not 0.5 <= max_silence_seconds <= 120):
        raise ValueError("maximum silence must be between 0.5 and 120 seconds")

    executable = ffmpeg or shutil.which("ffmpeg")
    if not executable:
        raise FileNotFoundError("ffmpeg executable was not found on PATH")

    command = [
        executable, "-hide_banner", "-loglevel", "info", "-nostdin",
        "-rw_timeout", str(int(timeout * 1_000_000)),
        # Prevent redirects or malformed playlists from switching FFmpeg to
        # local-file, device, or unrelated network protocols.
        "-protocol_whitelist", "https,tcp,tls,crypto",
        "-i", url, "-t", str(duration), "-map", "0:a:0", "-vn",
        "-af", "silencedetect=noise=-50dB:d=0.5",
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

    silence = _silence_metrics(result.stderr or "", duration)
    audible_ok = silence["max_silence_seconds"] <= max_silence_seconds
    return {
        "ok": audible_ok,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "endpoint_fingerprint": endpoint_fingerprint(url),
        "duration_requested_seconds": duration,
        "duration_decoded_seconds": round(decoded, 3),
        "elapsed_seconds": round(elapsed, 3),
        "decoder": Path(executable).name,
        "audio_decoded": True,
        "silence_checked": True,
        **silence,
        "silence_limit_seconds": round(max_silence_seconds, 3),
        "failure_reason": None if audible_ok else "excessive_continuous_silence",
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
    parser.add_argument("--max-silence-seconds", type=float,
                        default=float(os.environ.get("RF983_WATCHDOG_MAX_SILENCE_SECONDS", "3")),
                        help="maximum continuous silence accepted (default: 3 seconds)")
    parser.add_argument("--ffmpeg", help="FFmpeg executable path (default: PATH lookup)")
    parser.add_argument("--report", help="optional private JSON report path")
    args = parser.parse_args()
    if not args.url:
        print("FAIL: provide --url or set STREAM_URL", file=sys.stderr)
        return 2
    try:
        report = probe_stream(
            args.url, args.duration, args.timeout, ffmpeg=args.ffmpeg,
            max_silence_seconds=args.max_silence_seconds,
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
    if not report["ok"]:
        print("FAIL: public stream contains excessive continuous silence", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
