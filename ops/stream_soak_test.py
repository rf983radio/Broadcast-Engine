#!/usr/bin/env python3
"""Measure one continuous HTTPS audio-stream connection for a bounded duration.

This verifies HTTPS listener continuity, an audio-compatible response type,
minimum byte throughput and delivery. It does not decode audio or prove that
the bytes are valid audio; the separate FFmpeg audio probe performs that check.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
import re
import socket
import ipaddress
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from stream_identity import endpoint_fingerprint

READ_BYTES = 8192
_AUDIO_APPLICATION_TYPES = {"application/ogg", "application/x-ogg"}
DEFAULT_MIN_KBIT_S = 16.0


def _validate_https_listener_url(url: str, label: str, *,
                                 expected_host: str | None = None,
                                 resolver=None) -> str:
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} is invalid") from exc
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment or port not in (None, 443)):
        raise ValueError(
            f"{label} must be credential-free standard HTTPS without query or fragment"
        )
    host = parsed.hostname.rstrip(".").lower()
    if expected_host is not None and host != expected_host.rstrip(".").lower():
        raise ValueError(f"{label} must remain on the original public hostname")
    resolver = resolver or socket.getaddrinfo
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if (host == "localhost" or host.endswith((".local", ".internal", ".invalid",
                                                   ".example", ".test", ".localhost"))):
            raise ValueError(f"{label} must use a public DNS hostname") from None
        try:
            records = resolver(host, port or 443, type=socket.SOCK_STREAM)
            addresses = {ipaddress.ip_address(record[4][0]) for record in records}
        except (OSError, IndexError, KeyError, TypeError, ValueError):
            raise ValueError(f"{label} hostname did not resolve to valid public addresses") from None
        if not addresses or any(not item.is_global for item in addresses):
            raise ValueError(f"{label} hostname must resolve only to globally routable addresses")
    else:
        if not address.is_global:
            raise ValueError(f"{label} must not use a private or non-global IP address")
    return host


class HTTPSOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject redirects that downgrade transport or leave the original host."""

    def __init__(self, allowed_host: str, resolver=None):
        super().__init__()
        self.allowed_host = allowed_host
        self.resolver = resolver

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_https_listener_url(newurl, "stream redirect",
                                     expected_host=self.allowed_host,
                                     resolver=self.resolver)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_https(request, timeout):
    host = (urlsplit(request.full_url).hostname or "").rstrip(".").lower()
    opener = urllib.request.build_opener(HTTPSOnlyRedirectHandler(host))
    return opener.open(request, timeout=timeout)


def _validated_content_type(headers) -> str:
    raw = headers.get("Content-Type", "")
    if not isinstance(raw, str):
        raise ValueError("stream response has no valid Content-Type")
    if raw != raw.strip() or raw != raw.lower() or ";" in raw:
        raise ValueError("stream response Content-Type must be a normalized media type without parameters")
    media_type = raw
    valid_audio = (
        media_type.startswith("audio/")
        and re.fullmatch(
            r"[a-z0-9][a-z0-9.+_-]*/[a-z0-9][a-z0-9.+_-]*",
            media_type,
        ) is not None
    )
    if not (valid_audio or media_type in _AUDIO_APPLICATION_TYPES):
        raise ValueError("stream response Content-Type is not an accepted audio media type")
    return media_type


def measure_stream(url: str, duration: float, timeout: float,
                   opener: Callable | None = None,
                   clock: Callable[[], float] = time.monotonic,
                   min_kbit_s: float = DEFAULT_MIN_KBIT_S) -> dict:
    allowed_host = _validate_https_listener_url(url, "stream URL")
    if (isinstance(duration, bool) or not isinstance(duration, (int, float))
            or not math.isfinite(duration) or duration <= 0 or duration > 86400):
        raise ValueError("duration must be finite, greater than 0 and no more than 86400 seconds")
    if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout) or timeout <= 0):
        raise ValueError("timeout must be finite and positive")
    if (isinstance(min_kbit_s, bool) or not isinstance(min_kbit_s, (int, float))
            or not math.isfinite(min_kbit_s) or min_kbit_s <= 0 or min_kbit_s > 100000):
        raise ValueError("minimum throughput must be finite, greater than 0 and at most 100000 kbit/s")

    request = urllib.request.Request(
        url, headers={"User-Agent": "RF983-Stream-Soak/1.1", "Icy-MetaData": "0"}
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
        _validate_https_listener_url(final_url, "stream response URL",
                                     expected_host=allowed_host)
        content_type = _validated_content_type(response.headers)
        while clock() - started < duration:
            chunk = response.read(READ_BYTES)
            if not chunk:
                raise ValueError("stream ended before the soak duration completed")
            total_bytes += len(chunk)
            reads += 1
    elapsed = max(clock() - started, 0.001)
    average_kbit_s = (total_bytes * 8 / elapsed) / 1000
    if average_kbit_s < min_kbit_s:
        raise ValueError("stream average throughput is below the configured minimum")
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "endpoint_fingerprint": endpoint_fingerprint(url),
        "ok": True,
        "http_status": status,
        "content_type": content_type,
        "duration_seconds": round(elapsed, 3),
        "bytes_received": total_bytes,
        "read_operations": reads,
        "average_kbit_s": round(average_kbit_s, 2),
        "minimum_kbit_s": round(float(min_kbit_s), 2),
        "connections": 1,
        "public_dns_verified": True,
        "audio_decoded": False,
    }


def write_private_report(path: str | Path, report: dict) -> None:
    """Atomically write evidence with owner-only permissions."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        raise ValueError("report target must not be a symbolic link")
    fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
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
    parser.add_argument("--url", default=os.environ.get("RF983_PUBLIC_STREAM_URL", ""))
    parser.add_argument("--duration", type=float, default=300, help="soak duration in seconds (default: 300)")
    parser.add_argument("--timeout", type=float, default=15)
    parser.add_argument("--min-kbit-s", type=float,
                        default=float(os.environ.get("RF983_STREAM_SOAK_MIN_KBIT_S", DEFAULT_MIN_KBIT_S)),
                        help="minimum average transfer rate in kbit/s (default: 16)")
    parser.add_argument("--report", help="optional JSON report path")
    args = parser.parse_args()
    if not args.url:
        print("FAIL: provide --url or set RF983_PUBLIC_STREAM_URL", file=sys.stderr)
        return 2
    try:
        report = measure_stream(args.url, args.duration, args.timeout,
                                min_kbit_s=args.min_kbit_s)
        if args.report:
            write_private_report(args.report, report)
    except (OSError, ValueError, urllib.error.URLError, TimeoutError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
