#!/usr/bin/env python3
"""Measure one continuous HTTPS audio-stream connection for a bounded duration.

This verifies HTTPS listener continuity, an audio-compatible response type and
byte delivery. It does not decode audio or prove that the bytes are valid audio;
the separate FFmpeg audio probe performs that check.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

READ_BYTES = 8192
_AUDIO_APPLICATION_TYPES = {"application/ogg", "application/x-ogg", "application/octet-stream"}


class HTTPSOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject redirects that downgrade transport or introduce URL credentials."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urlsplit(newurl)
        try:
            port = parsed.port
        except ValueError as exc:
            raise ValueError("stream redirect contains an invalid port") from exc
        if (parsed.scheme != "https" or not parsed.hostname
                or parsed.username or parsed.password or port not in (None, 443)):
            raise ValueError("stream redirect must remain on credential-free standard HTTPS")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_https(request, timeout):
    opener = urllib.request.build_opener(HTTPSOnlyRedirectHandler())
    return opener.open(request, timeout=timeout)


def _validated_content_type(headers) -> str:
    raw = headers.get("Content-Type", "")
    if not isinstance(raw, str):
        raise ValueError("stream response has no valid Content-Type")
    media_type = raw.split(";", 1)[0].strip().lower()
    if not (media_type.startswith("audio/") or media_type in _AUDIO_APPLICATION_TYPES):
        raise ValueError("stream response Content-Type is not an accepted audio media type")
    return media_type


def measure_stream(url: str, duration: float, timeout: float,
                   opener: Callable | None = None,
                   clock: Callable[[], float] = time.monotonic) -> dict:
    parsed = urlsplit(url)
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("stream URL contains an invalid port") from exc
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment or port not in (None, 443)):
        raise ValueError("stream URL must be an absolute credential-free HTTPS URL on port 443 without query or fragment")
    if (isinstance(duration, bool) or not isinstance(duration, (int, float))
            or not math.isfinite(duration) or duration <= 0 or duration > 86400):
        raise ValueError("duration must be finite, greater than 0 and no more than 86400 seconds")
    if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout) or timeout <= 0):
        raise ValueError("timeout must be finite and positive")
    request = urllib.request.Request(
        url, headers={"User-Agent": "RF983-Stream-Soak/1.0", "Icy-MetaData": "0"}
    )
    started = clock()
    total_bytes = 0
    reads = 0
    with (opener or _open_https)(request, timeout=timeout) as response:
        status = getattr(response, "status", None)
        if status is None:
            status = response.getcode()
        if not 200 <= status < 300:
            raise ValueError(f"stream returned HTTP {status}")
        final_url = response.geturl() if hasattr(response, "geturl") else url
        final = urlsplit(final_url)
        if final.scheme != "https" or not final.hostname or final.username or final.password:
            raise ValueError("stream response did not remain on credential-free HTTPS")
        content_type = _validated_content_type(response.headers)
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
    if not report["ok"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
