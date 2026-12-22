#!/usr/bin/env python3
"""Fail-closed, read-only audit of host wall-clock synchronization for RF983."""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from typing import Callable

_OFFSET = re.compile(r"System time\s*:\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s+seconds\s+(?:slow|fast)\s+of\s+NTP time", re.IGNORECASE)


def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, timeout=5, check=False)


def audit_clock_sync(
    *,
    runner: Callable[[list[str]], subprocess.CompletedProcess[str]] = _run,
    max_offset_seconds: float = 0.5,
) -> dict:
    """Check systemd-timesyncd/chrony without changing host time or services."""
    if isinstance(max_offset_seconds, bool) or not isinstance(max_offset_seconds, (int, float)):
        raise ValueError("maximum clock offset must be numeric")
    if not 0 < max_offset_seconds <= 5:
        raise ValueError("maximum clock offset must be greater than 0 and at most 5 seconds")

    checks: list[dict] = []
    source = "unavailable"
    try:
        result = runner(["timedatectl", "show", "--property=NTPSynchronized", "--value"])
        if result.returncode == 0:
            value = result.stdout.strip().lower()
            if value in {"yes", "no"}:
                source = "systemd-timesyncd"
                ok = value == "yes"
                checks.append({
                    "name": "system_clock_synchronized",
                    "ok": ok,
                    "detail": "system clock reports synchronized" if ok else "system clock is not synchronized",
                })
                return {
                    "schema_version": 1, "ok": ok, "source": source,
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "checks": checks,
                    "scope": "read-only point-in-time synchronization status; does not configure NTP",
                }
    except (OSError, subprocess.SubprocessError):
        pass

    try:
        result = runner(["chronyc", "tracking"])
        if result.returncode == 0:
            source = "chrony"
            output = result.stdout
            leap = re.search(r"^Leap status\s*:\s*(.+?)\s*$", output, re.MULTILINE | re.IGNORECASE)
            offset = _OFFSET.search(output)
            leap_ok = bool(leap and leap.group(1).strip().lower() == "normal")
            offset_value = float(offset.group(1)) if offset else None
            offset_ok = offset_value is not None and abs(offset_value) <= max_offset_seconds
            checks.extend([
                {
                    "name": "chrony_leap_status",
                    "ok": leap_ok,
                    "detail": "chrony reports normal leap status" if leap_ok else "chrony leap status is missing or not normal",
                },
                {
                    "name": "chrony_clock_offset",
                    "ok": offset_ok,
                    "detail": "chrony clock offset is within the configured limit" if offset_ok else "chrony clock offset is missing or exceeds the configured limit",
                },
            ])
            ok = all(item["ok"] for item in checks)
            return {
                "schema_version": 1, "ok": ok, "source": source,
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "max_offset_seconds": max_offset_seconds,
                "checks": checks,
                "scope": "read-only point-in-time synchronization status; does not configure NTP",
            }
    except (OSError, subprocess.SubprocessError, ValueError):
        pass

    checks.append({
        "name": "system_clock_synchronized",
        "ok": False,
        "detail": "neither systemd time synchronization nor chrony could verify a synchronized clock",
    })
    return {
        "schema_version": 1, "ok": False, "source": source,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "checks": checks,
        "scope": "read-only point-in-time synchronization status; does not configure NTP",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-offset-seconds", type=float, default=0.5)
    args = parser.parse_args()
    try:
        report = audit_clock_sync(max_offset_seconds=args.max_offset_seconds)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
