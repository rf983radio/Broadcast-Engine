#!/usr/bin/env python3
"""Minimal dependency-free HTTP audio stream health check.

Configure STREAM_URL in the environment. This checks that the endpoint responds
successfully and returns audio bytes; it does not prove continuous uptime.
"""
from __future__ import annotations

import os
import sys
import urllib.error
import urllib.request

STREAM_URL = os.environ.get("STREAM_URL", "").strip()
TIMEOUT = float(os.environ.get("STREAM_CHECK_TIMEOUT", "10"))
READ_BYTES = 4096


def main() -> int:
    if not STREAM_URL:
        print("FAIL: STREAM_URL is not configured", file=sys.stderr)
        return 2

    request = urllib.request.Request(
        STREAM_URL,
        headers={"User-Agent": "RF983-Radio-HealthCheck/1.0", "Icy-MetaData": "0"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            status = getattr(response, "status", response.getcode())
            content_type = response.headers.get("Content-Type", "unknown")
            payload = response.read(READ_BYTES)

            if not 200 <= status < 300:
                print(f"FAIL: HTTP status {status}", file=sys.stderr)
                return 1
            if not payload:
                print("FAIL: stream returned no audio data", file=sys.stderr)
                return 1

            print(
                f"OK: HTTP {status}; content-type={content_type}; "
                f"received={len(payload)} bytes"
            )
            return 0
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        print(f"FAIL: stream check error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
