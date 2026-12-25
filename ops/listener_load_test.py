#!/usr/bin/env python3
"""Run a bounded concurrent-listener smoke test against one public HTTPS stream.

Each worker opens one listener connection and reads a small byte sample. This
is a connection/byte-delivery probe, not an audio decoder or capacity benchmark.
Use conservative listener counts on a real stream.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
import re
import stat
import secrets
import socket
import ipaddress
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable
from urllib.parse import urljoin, urlsplit

from stream_identity import endpoint_fingerprint

MAX_LISTENERS = 100
DEFAULT_READ_BYTES = 4096
MAX_READ_BYTES = 1024 * 1024
MAX_TIMEOUT_SECONDS = 60
MAX_REDIRECTS = 3
_AUDIO_APPLICATION_TYPES = {"application/ogg", "application/x-ogg"}

# Snapshot dir_fd support once at import. os.open can be wrapped by test
# instrumentation; comparing that temporary wrapper by identity with
# os.supports_dir_fd at call time incorrectly reports a capable POSIX host
# as unsupported.
_DIR_FD_REPORT_WRITES_SUPPORTED = all(
    operation in getattr(os, "supports_dir_fd", set())
    for operation in (os.open, os.mkdir, os.stat, os.rename)
)


def _validate_https_stream_url(url: str) -> tuple[str, str, int]:
    if not isinstance(url, str) or not url or any(ch.isspace() for ch in url):
        raise ValueError("stream URL must be a valid canonical HTTPS URL")
    try:
        parsed = urlsplit(url)
        port = parsed.port if parsed.port is not None else 443
    except ValueError as exc:
        raise ValueError("stream URL has an invalid authority or port") from exc
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or port != 443
        or parsed.query
        or parsed.fragment
        or not parsed.path.startswith("/")
    ):
        raise ValueError(
            "stream URL must use HTTPS on port 443 without credentials, query or fragment"
        )
    return parsed.scheme, parsed.hostname.lower().rstrip("."), port


def _validate_public_dns(host: str, port: int = 443, resolver=None) -> None:
    """Fail closed unless every resolved address is globally routable."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        normalized = host.rstrip(".").lower()
        if (normalized == "localhost" or normalized.endswith(
            (".local", ".internal", ".invalid", ".example", ".test", ".localhost")
        )):
            raise ValueError("stream hostname must be a public DNS name") from None
        resolve = resolver or socket.getaddrinfo
        try:
            records = resolve(normalized, port, type=socket.SOCK_STREAM)
            addresses = {ipaddress.ip_address(record[4][0]) for record in records}
        except (OSError, IndexError, KeyError, TypeError, ValueError):
            raise ValueError("stream hostname did not resolve to valid public addresses") from None
        if not addresses or any(not item.is_global for item in addresses):
            raise ValueError("stream hostname must resolve only to globally routable addresses")
    else:
        if not address.is_global:
            raise ValueError("stream URL must not use a private or non-global IP address")


def _validated_audio_content_type(headers) -> str:
    """Reject successful HTTP responses that are not recognisable audio streams."""
    raw = headers.get("Content-Type", "")
    if not isinstance(raw, str):
        raise ValueError("listener response has no valid Content-Type")
    if raw != raw.strip() or raw != raw.lower() or ";" in raw:
        raise ValueError("listener response Content-Type must be a normalized media type without parameters")
    media_type = raw
    valid_audio = (
        media_type.startswith("audio/")
        and re.fullmatch(r"[a-z0-9][a-z0-9.+_-]*/[a-z0-9][a-z0-9.+_-]*", media_type) is not None
    )
    if not (valid_audio or media_type in _AUDIO_APPLICATION_TYPES):
        raise ValueError("listener response Content-Type is not an accepted audio media type")
    return media_type


class _SameOriginHTTPSRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Permit only a small number of redirects to the original HTTPS origin."""

    def __init__(self, original_url: str, resolver=None):
        super().__init__()
        self.origin = _validate_https_stream_url(original_url)
        self.resolver = resolver
        self.max_redirections = MAX_REDIRECTS
        self.max_repeats = MAX_REDIRECTS

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            destination = urlsplit(newurl)
            destination_url = urljoin(req.full_url, newurl)
            origin = _validate_https_stream_url(destination_url)
        except (TypeError, ValueError):
            return None
        if origin != self.origin or destination.query or destination.fragment:
            return None
        try:
            _validate_public_dns(origin[1], origin[2], self.resolver)
        except ValueError:
            return None
        return super().redirect_request(req, fp, code, msg, headers, destination_url)


def probe_listener(url: str, timeout: float, read_bytes: int,
                   opener: Callable | None = None,
                   clock: Callable[[], float] = time.monotonic,
                   resolver=None) -> dict:
    started = clock()
    request = urllib.request.Request(
        url, headers={"User-Agent": "RF983-Listener-Probe/1.1", "Icy-MetaData": "0"}
    )
    if opener is None:
        safe_opener = urllib.request.build_opener(
            _SameOriginHTTPSRedirectHandler(url, resolver=resolver)
        )
        open_response = safe_opener.open
    else:
        # Dependency injection is retained for deterministic, network-free tests.
        open_response = opener
    with open_response(request, timeout=timeout) as response:
        status = getattr(response, "status", None)
        if status is None:
            status = response.getcode()
        if not 200 <= status < 300:
            raise ValueError(f"HTTP {status}")
        content_type = _validated_audio_content_type(response.headers)
        payload = response.read(read_bytes)
        if not payload:
            raise ValueError("empty stream response")
    return {
        "ok": True,
        "bytes_received": len(payload),
        "latency_ms": round(max(clock() - started, 0) * 1000, 2),
        "content_type": content_type,
        "http_status": status,
    }


def run_load_test(url: str, listeners: int = 5, timeout: float = 10,
                  read_bytes: int = DEFAULT_READ_BYTES,
                  opener: Callable | None = None,
                  clock: Callable[[], float] = time.monotonic,
                  resolver=None) -> dict:
    origin = _validate_https_stream_url(url)
    _validate_public_dns(origin[1], origin[2], resolver)
    if isinstance(listeners, bool) or not isinstance(listeners, int) or not 1 <= listeners <= MAX_LISTENERS:
        raise ValueError(f"listeners must be between 1 and {MAX_LISTENERS}")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 < timeout <= MAX_TIMEOUT_SECONDS:
        raise ValueError(f"timeout must be greater than 0 and at most {MAX_TIMEOUT_SECONDS} seconds")
    if isinstance(read_bytes, bool) or not isinstance(read_bytes, int) or not 1 <= read_bytes <= MAX_READ_BYTES:
        raise ValueError(f"read_bytes must be between 1 and {MAX_READ_BYTES}")

    successes: list[dict] = []
    errors: dict[str, int] = {}
    with ThreadPoolExecutor(max_workers=listeners) as pool:
        futures = [
            pool.submit(probe_listener, url, timeout, read_bytes, opener, clock, resolver)
            for _ in range(listeners)
        ]
        for future in as_completed(futures):
            try:
                successes.append(future.result())
            except Exception as exc:
                name = type(exc).__name__
                errors[name] = errors.get(name, 0) + 1

    latencies = sorted(item["latency_ms"] for item in successes)
    p95_index = max(0, math.ceil(len(latencies) * 0.95) - 1) if latencies else 0
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "endpoint_fingerprint": endpoint_fingerprint(url),
        "ok": len(successes) == listeners,
        "public_dns_verified": True,
        "attempted_listeners": listeners,
        "successful_listeners": len(successes),
        "failed_listeners": listeners - len(successes),
        "connections_opened": listeners,
        "total_bytes_received": sum(item["bytes_received"] for item in successes),
        "average_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else None,
        "p95_latency_ms": latencies[p95_index] if latencies else None,
        "content_types": sorted({item["content_type"] for item in successes}),
        "errors_by_type": errors,
        "audio_decoded": False,
        "capacity_certified": False,
    }


def write_private_report(path: str | Path, report: dict) -> None:
    """Atomically write private evidence through a pinned, no-follow directory."""
    target = Path(path)
    if not target.is_absolute() or ".." in target.parts or not target.name:
        raise ValueError("report path must be an absolute normalized file path")
    if not isinstance(report, dict):
        raise ValueError("report must be a JSON object")

    directory_flag = getattr(os, "O_DIRECTORY", 0)
    nofollow_flag = getattr(os, "O_NOFOLLOW", 0)
    if (
        not directory_flag or not nofollow_flag
        or not _DIR_FD_REPORT_WRITES_SUPPORTED
    ):
        raise OSError("race-resistant private report writing is unavailable")

    parent_fd = os.open("/", os.O_RDONLY | directory_flag)
    temporary = None
    open_fd = None
    try:
        for component in target.parent.parts[1:]:
            try:
                next_fd = os.open(
                    component, os.O_RDONLY | directory_flag | nofollow_flag,
                    dir_fd=parent_fd,
                )
            except FileNotFoundError:
                try:
                    os.mkdir(component, mode=0o700, dir_fd=parent_fd)
                except FileExistsError:
                    pass
                next_fd = os.open(
                    component, os.O_RDONLY | directory_flag | nofollow_flag,
                    dir_fd=parent_fd,
                )
            except OSError as exc:
                try:
                    component_info = os.stat(
                        component, dir_fd=parent_fd, follow_symlinks=False
                    )
                except OSError:
                    raise
                if stat.S_ISLNK(component_info.st_mode):
                    raise ValueError(
                        "report path must not contain symbolic links"
                    ) from exc
                raise
            os.close(parent_fd)
            parent_fd = next_fd

        try:
            target_info = os.stat(target.name, dir_fd=parent_fd, follow_symlinks=False)
        except FileNotFoundError:
            target_info = None
        if target_info is not None:
            if stat.S_ISLNK(target_info.st_mode):
                raise ValueError("report path must not contain symbolic links")
            if not stat.S_ISREG(target_info.st_mode):
                raise ValueError("report target must be a regular file")
            if target_info.st_nlink != 1:
                raise ValueError("report target must not have hard links")

        temporary = f".{target.name}.{secrets.token_hex(12)}.tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow_flag
        open_fd = os.open(temporary, flags, 0o600, dir_fd=parent_fd)
        os.fchmod(open_fd, 0o600)
        with os.fdopen(open_fd, "w", encoding="utf-8") as handle:
            open_fd = None
            json.dump(report, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.rename(
            temporary, target.name,
            src_dir_fd=parent_fd, dst_dir_fd=parent_fd,
        )
        temporary = None
        os.fsync(parent_fd)
    finally:
        if open_fd is not None:
            os.close(open_fd)
        if temporary is not None:
            try:
                os.unlink(temporary, dir_fd=parent_fd)
            except OSError:
                pass
        os.close(parent_fd)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.environ.get(
        "RF983_PUBLIC_STREAM_URL", os.environ.get("STREAM_URL", "")
    ))
    parser.add_argument("--listeners", type=int, default=5)
    parser.add_argument("--timeout", type=float, default=10)
    parser.add_argument("--read-bytes", type=int, default=DEFAULT_READ_BYTES)
    parser.add_argument("--report", help="optional private JSON report path")
    args = parser.parse_args()
    if not args.url:
        print("FAIL: provide --url or set RF983_PUBLIC_STREAM_URL", file=sys.stderr)
        return 2
    try:
        report = run_load_test(args.url, args.listeners, args.timeout, args.read_bytes)
        if args.report:
            write_private_report(args.report, report)
    except ValueError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"FAIL: report or stream I/O failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
