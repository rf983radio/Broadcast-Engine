#!/usr/bin/env python3
"""Decode a bounded sample from the public HTTPS listener with local FFmpeg.

This is an independent audio-decode smoke test. It does not certify the whole
stream, programme schedule, rights, listener capacity, or continuous uptime.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from typing import Callable

from stream_soak_test import (
    HTTPSOnlyRedirectHandler,
    _validate_https_listener_url,
    _validated_content_type,
    write_private_report,
)

DEFAULT_MAX_BYTES = 4 * 1024 * 1024
MAX_BYTES = 16 * 1024 * 1024
MAX_NETWORK_TIMEOUT = 30
MAX_DOWNLOAD_SECONDS = 120
MAX_DECODER_TIMEOUT = 60
READ_SIZE = 8192


def decode_listener_sample(
    url: str,
    *,
    ffmpeg: str = "ffmpeg",
    max_bytes: int = DEFAULT_MAX_BYTES,
    network_timeout: float = 10,
    max_download_seconds: float = 30,
    decoder_timeout: float = 20,
    opener: Callable | None = None,
    decoder: Callable | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    """Fetch a bounded HTTPS sample and require FFmpeg to decode an audio stream."""
    allowed_host = _validate_https_listener_url(url, "stream URL")
    if not isinstance(ffmpeg, str) or not ffmpeg or any(ch.isspace() for ch in ffmpeg):
        raise ValueError("ffmpeg must be a non-empty executable name or path")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or not 4096 <= max_bytes <= MAX_BYTES:
        raise ValueError(f"max_bytes must be between 4096 and {MAX_BYTES}")
    for name, value, maximum in (
        ("network_timeout", network_timeout, MAX_NETWORK_TIMEOUT),
        ("max_download_seconds", max_download_seconds, MAX_DOWNLOAD_SECONDS),
        ("decoder_timeout", decoder_timeout, MAX_DECODER_TIMEOUT),
    ):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 < value <= maximum:
            raise ValueError(f"{name} must be finite, positive and at most {maximum} seconds")

    request = urllib.request.Request(
        url, headers={"User-Agent": "RF983-Audio-Decode-Probe/1.0", "Icy-MetaData": "0"}
    )
    safe_opener = opener or urllib.request.build_opener(
        HTTPSOnlyRedirectHandler(allowed_host)
    ).open
    started = clock()
    payload = bytearray()
    with safe_opener(request, timeout=network_timeout) as response:
        status = getattr(response, "status", None)
        if status is None:
            status = response.getcode()
        if not 200 <= status < 300:
            raise ValueError(f"listener returned HTTP {status}")
        final_url = response.geturl() if hasattr(response, "geturl") else url
        _validate_https_listener_url(
            final_url, "stream response URL", expected_host=allowed_host
        )
        content_type = _validated_content_type(response.headers)
        while len(payload) < max_bytes:
            if clock() - started >= max_download_seconds:
                raise ValueError("listener sample download exceeded the configured time limit")
            chunk = response.read(min(READ_SIZE, max_bytes - len(payload)))
            if not chunk:
                break
            payload.extend(chunk)

    if len(payload) < 4096:
        raise ValueError("listener sample is too short for a meaningful decode attempt")

    if decoder is None:
        executable = shutil.which(ffmpeg) if os.path.sep not in ffmpeg else ffmpeg
        if not executable:
            raise FileNotFoundError("FFmpeg executable was not found")
        run_decoder = subprocess.run
    else:
        # An injected decoder keeps the tests independent of a local FFmpeg install.
        executable = ffmpeg
        run_decoder = decoder
    command = [
        executable, "-nostdin", "-hide_banner", "-loglevel", "error",
        "-xerror", "-err_detect", "explode", "-i", "pipe:0",
        "-map", "0:a:0", "-f", "null", "-",
    ]
    try:
        result = run_decoder(
            command,
            input=bytes(payload),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=decoder_timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise ValueError("FFmpeg decode exceeded the configured timeout") from None
    if getattr(result, "returncode", 1) != 0:
        raise ValueError("FFmpeg could not decode a valid audio stream sample")

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ok": True,
        "http_status": status,
        "content_type": content_type,
        "sample_bytes": len(payload),
        "sample_limit_bytes": max_bytes,
        "sample_limit_reached": len(payload) == max_bytes,
        "audio_decoded": True,
        "decoder": "ffmpeg",
        "elapsed_ms": round(max(clock() - started, 0) * 1000, 2),
        "whole_stream_certified": False,
        "capacity_certified": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.environ.get("RF983_PUBLIC_STREAM_URL", ""))
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    parser.add_argument("--network-timeout", type=float, default=10)
    parser.add_argument("--max-download-seconds", type=float, default=30)
    parser.add_argument("--decoder-timeout", type=float, default=20)
    parser.add_argument("--report", help="optional private JSON report path")
    args = parser.parse_args()
    if not args.url:
        print("FAIL: provide --url or set RF983_PUBLIC_STREAM_URL", file=sys.stderr)
        return 2
    try:
        report = decode_listener_sample(
            args.url, ffmpeg=args.ffmpeg, max_bytes=args.max_bytes,
            network_timeout=args.network_timeout,
            max_download_seconds=args.max_download_seconds,
            decoder_timeout=args.decoder_timeout,
        )
        if args.report:
            write_private_report(args.report, report)
    except ValueError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"FAIL: local or listener I/O failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
