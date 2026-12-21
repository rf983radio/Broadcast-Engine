#!/usr/bin/env python3
"""Run a bounded concurrent-listener smoke test against one public stream URL.

Each worker opens one HTTP listener connection and reads a small byte sample.
This is a connection/byte-delivery probe, not an audio decoder or capacity
benchmark. Use conservative listener counts on a real stream.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable

MAX_LISTENERS = 100
DEFAULT_READ_BYTES = 4096
MAX_READ_BYTES = 1024 * 1024


def probe_listener(url: str, timeout: float, read_bytes: int,
                   opener: Callable = urllib.request.urlopen,
                   clock: Callable[[], float] = time.monotonic) -> dict:
    started = clock()
    request = urllib.request.Request(
        url, headers={"User-Agent": "RF983-Listener-Probe/1.0", "Icy-MetaData": "0"}
    )
    with opener(request, timeout=timeout) as response:
        status = getattr(response, "status", None)
        if status is None:
            status = response.getcode()
        if not 200 <= status < 300:
            raise ValueError(f"HTTP {status}")
        content_type = response.headers.get("Content-Type", "unknown")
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
                  opener: Callable = urllib.request.urlopen,
                  clock: Callable[[], float] = time.monotonic) -> dict:
    if not url.startswith(("http://", "https://")):
        raise ValueError("stream URL must use HTTP or HTTPS")
    if not 1 <= listeners <= MAX_LISTENERS:
        raise ValueError(f"listeners must be between 1 and {MAX_LISTENERS}")
    if timeout <= 0:
        raise ValueError("timeout must be positive")
    if not 1 <= read_bytes <= MAX_READ_BYTES:
        raise ValueError(f"read_bytes must be between 1 and {MAX_READ_BYTES}")

    successes: list[dict] = []
    errors: dict[str, int] = {}
    with ThreadPoolExecutor(max_workers=listeners) as pool:
        futures = [
            pool.submit(probe_listener, url, timeout, read_bytes, opener, clock)
            for _ in range(listeners)
        ]
        for future in as_completed(futures):
            try:
                successes.append(future.result())
            except Exception as exc:
                name = type(exc).__name__
                errors[name] = errors.get(name, 0) + 1

    latencies = sorted(item["latency_ms"] for item in successes)
    p95_index = max(0, int((len(latencies) - 1) * 0.95)) if latencies else 0
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ok": len(successes) == listeners,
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.environ.get("STREAM_URL", ""))
    parser.add_argument("--listeners", type=int, default=5)
    parser.add_argument("--timeout", type=float, default=10)
    parser.add_argument("--read-bytes", type=int, default=DEFAULT_READ_BYTES)
    parser.add_argument("--report", help="optional JSON report path")
    args = parser.parse_args()
    if not args.url:
        print("FAIL: provide --url or set STREAM_URL", file=sys.stderr)
        return 2
    try:
        report = run_load_test(args.url, args.listeners, args.timeout, args.read_bytes)
    except ValueError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 2
    rendered = json.dumps(report, indent=2)
    print(rendered)
    if args.report:
        target = Path(args.report)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(rendered + "\n", encoding="utf-8")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
