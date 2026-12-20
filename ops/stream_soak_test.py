#!/usr/bin/env python3
"""Measure one continuous HTTP audio-stream connection for a bounded duration.

This verifies endpoint continuity and byte delivery only. It does not decode
audio or prove that the bytes are valid audio.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

READ_BYTES = 8192


def measure_stream(url: str, duration: float, timeout: float,
                   opener: Callable = urllib.request.urlopen,
                   clock: Callable[[], float] = time.monotonic) -> dict:
    if not url.startswith(("http://", "https://")):
        raise ValueError("stream URL must use HTTP or HTTPS")
    if duration <= 0 or duration > 86400:
        raise ValueError("duration must be greater than 0 and no more than 86400 seconds")
    if timeout <= 0:
        raise ValueError("timeout must be positive")
    request = urllib.request.Request(
        url, headers={"User-Agent": "RF983-Stream-Soak/1.0", "Icy-MetaData": "0"}
    )
    started = clock()
    total_bytes = 0
    reads = 0
    with opener(request, timeout=timeout) as response:
        status = getattr(response, "status", None)
        if status is None:
            status = response.getcode()
        if not 200 <= status < 300:
            raise ValueError(f"stream returned HTTP {status}")
        content_type = response.headers.get("Content-Type", "unknown")
        while clock() - started < duration:
            chunk = response.read(READ_BYTES)
            if not chunk:
                raise ValueError("stream ended before the soak duration completed")
            total_bytes += len(chunk)
            reads += 1
    elapsed = max(clock() - started, 0.001)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ok": True,
        "http_status": status,
        "content_type": content_type,
        "duration_seconds": round(elapsed, 3),
        "bytes_received": total_bytes,
        "read_operations": reads,
        "average_kbit_s": round((total_bytes * 8 / elapsed) / 1000, 2),
        "connections": 1,
        "audio_decoded": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.environ.get("STREAM_URL", ""))
    parser.add_argument("--duration", type=float, default=300, help="soak duration in seconds (default: 300)")
    parser.add_argument("--timeout", type=float, default=15)
    parser.add_argument("--report", help="optional JSON report path")
    args = parser.parse_args()
    if not args.url:
        print("FAIL: provide --url or set STREAM_URL", file=sys.stderr)
        return 2
    try:
        report = measure_stream(args.url, args.duration, args.timeout)
    except (OSError, ValueError, urllib.error.URLError, TimeoutError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    rendered = json.dumps(report, indent=2)
    print(rendered)
    if args.report:
        target = Path(args.report)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(rendered + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
