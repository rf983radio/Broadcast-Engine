#!/usr/bin/env python3
"""Fail-closed audit of fresh RF983 Cloud host and network telemetry.

This is a local, read-only gate. It validates the private host snapshot and
network-egress sampler state; it does not probe the Internet or change services.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_REQUIRED_SERVICES = (
    "nginx.service",
    "icecast2.service",
    "rf983-control.service",
    "rf983-playout.service",
    "rf983-monitor.service",
    "rf983-watchdog.service",
)
_INTERFACE = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")
_FUTURE_SKEW_SECONDS = 30


def _check(name: str, ok: bool, detail: str) -> dict:
    return {"name": name, "ok": bool(ok), "detail": detail}


def _read_private_json(path: str | Path) -> tuple[dict | None, str | None]:
    target = Path(path)
    try:
        metadata = target.lstat()
        if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
            return None, "must be a regular, non-symlink file"
        if stat.S_IMODE(metadata.st_mode) & 0o077:
            return None, "file permissions must not grant group or other access"
        raw = target.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return None, f"cannot read file ({type(exc).__name__})"
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return None, "file does not contain valid JSON"
    if not isinstance(value, dict):
        return None, "JSON root must be an object"
    return value, None


def _age_check(name: str, timestamp: float, now: float, maximum_age: int) -> dict:
    age = now - timestamp
    if age < -_FUTURE_SKEW_SECONDS:
        return _check(name, False, "timestamp is more than 30 seconds in the future")
    if age < 0:
        age = 0
    ok = age <= maximum_age
    return _check(
        name, ok,
        f"telemetry age is {int(age)} seconds (maximum {maximum_age})"
        if ok else f"telemetry is stale: {int(age)} seconds old (maximum {maximum_age})",
    )


def _parse_snapshot_time(value: object) -> float | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc).timestamp()


def audit_cloud_runtime(
    *,
    snapshot_file: str | Path,
    egress_state_file: str | Path,
    interface: str,
    max_snapshot_age_seconds: int = 1800,
    max_egress_age_seconds: int = 1800,
    max_memory_percent: float = 90.0,
    max_disk_percent: float = 85.0,
    required_services: tuple[str, ...] = DEFAULT_REQUIRED_SERVICES,
    now: datetime | None = None,
) -> dict:
    """Validate current host snapshot and egress state without changing either."""
    if not isinstance(interface, str) or not _INTERFACE.fullmatch(interface):
        raise ValueError("interface must be a valid Linux interface name")
    for name, value in (("max_snapshot_age_seconds", max_snapshot_age_seconds),
                        ("max_egress_age_seconds", max_egress_age_seconds)):
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError(f"{name} must be a positive integer")
    for name, value in (("max_memory_percent", max_memory_percent),
                        ("max_disk_percent", max_disk_percent)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 < value <= 100:
            raise ValueError(f"{name} must be greater than 0 and at most 100")
    if not required_services or any(
        not isinstance(item, str) or not item.endswith(".service") or "/" in item
        for item in required_services
    ):
        raise ValueError("required_services must contain valid systemd service unit names")

    instant = now or datetime.now(timezone.utc)
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    now_epoch = instant.astimezone(timezone.utc).timestamp()
    checks: list[dict] = []

    snapshot, error = _read_private_json(snapshot_file)
    if error:
        checks.append(_check("host_snapshot_file", False, error))
    else:
        checks.append(_check("host_snapshot_file", True, "host snapshot is readable JSON"))
        checks.append(_check(
            "host_snapshot_schema", snapshot.get("schema_version") == 1,
            "host snapshot schema version is supported"
            if snapshot.get("schema_version") == 1 else "host snapshot schema version must be 1",
        ))
        snapshot_time = _parse_snapshot_time(snapshot.get("checked_at"))
        if snapshot_time is None:
            checks.append(_check("host_snapshot_timestamp", False,
                                 "checked_at must be an ISO-8601 timestamp with timezone"))
        else:
            checks.append(_age_check(
                "host_snapshot_freshness", snapshot_time, now_epoch,
                max_snapshot_age_seconds,
            ))

        for key, limit in (("memory", max_memory_percent), ("disk", max_disk_percent)):
            metric = snapshot.get(key)
            valid = isinstance(metric, dict) and metric.get("available") is True
            percent = metric.get("used_percent") if valid else None
            valid = valid and not isinstance(percent, bool) and isinstance(percent, (int, float)) and math.isfinite(percent) and 0 <= percent <= 100
            if not valid:
                checks.append(_check(f"{key}_telemetry", False,
                                     f"{key} usage metric is missing or invalid"))
            else:
                checks.append(_check(
                    f"{key}_usage", percent < limit,
                    f"{key} usage is {percent:.1f}% (must be below {limit:.1f}%)"
                    if percent < limit else
                    f"{key} usage is {percent:.1f}% (limit is below {limit:.1f}%)",
                ))

        services = snapshot.get("services")
        for unit in required_services:
            state = services.get(unit) if isinstance(services, dict) else None
            checks.append(_check(
                f"service_{unit}", state == "active",
                f"{unit} is active" if state == "active"
                else f"{unit} must be active (reported: {state if isinstance(state, str) else 'missing'})",
            ))

    egress, error = _read_private_json(egress_state_file)
    if error:
        checks.append(_check("egress_state_file", False, error))
    else:
        checks.append(_check("egress_state_file", True, "egress sampler state is readable JSON"))
        schema_ok = egress.get("schema_version") == 1
        checks.append(_check(
            "egress_state_schema", schema_ok,
            "egress state schema version is supported"
            if schema_ok else "egress state schema version must be 1",
        ))
        actual_interface = egress.get("interface")
        checks.append(_check(
            "egress_interface", actual_interface == interface,
            f"egress interface matches configured interface {interface}"
            if actual_interface == interface else
            f"egress interface does not match configured interface {interface}",
        ))
        counter = egress.get("tx_bytes")
        counter_ok = isinstance(counter, int) and not isinstance(counter, bool) and counter >= 0
        checks.append(_check(
            "egress_counter", counter_ok,
            "egress transmit counter is valid" if counter_ok
            else "egress transmit counter must be a non-negative integer",
        ))
        sampled_at = egress.get("sampled_at")
        timestamp_ok = (
            isinstance(sampled_at, (int, float)) and not isinstance(sampled_at, bool)
            and math.isfinite(sampled_at) and sampled_at > 0
        )
        if not timestamp_ok:
            checks.append(_check("egress_timestamp", False,
                                 "egress sampled_at must be a positive finite Unix timestamp"))
        else:
            checks.append(_age_check(
                "egress_freshness", float(sampled_at), now_epoch,
                max_egress_age_seconds,
            ))

    failed = sum(1 for item in checks if not item["ok"])
    return {
        "schema_version": 1,
        "ready": failed == 0,
        "passed": len(checks) - failed,
        "failed": failed,
        "checks": checks,
        "scope": (
            "read-only local telemetry gate; validates snapshot freshness, memory/disk "
            "thresholds, required systemd service states and egress sampler freshness; "
            "does not establish public reachability, decoded audio, listener capacity, "
            "measured billing usage or uptime"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot-file", default="/var/lib/rf983/cloud-host-snapshot.json")
    parser.add_argument("--egress-state-file", default="/var/lib/rf983/network-egress-state.json")
    parser.add_argument("--interface", required=True)
    parser.add_argument("--max-snapshot-age-seconds", type=int, default=1800)
    parser.add_argument("--max-egress-age-seconds", type=int, default=1800)
    parser.add_argument("--max-memory-percent", type=float, default=90.0)
    parser.add_argument("--max-disk-percent", type=float, default=85.0)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        report = audit_cloud_runtime(
            snapshot_file=args.snapshot_file,
            egress_state_file=args.egress_state_file,
            interface=args.interface,
            max_snapshot_age_seconds=args.max_snapshot_age_seconds,
            max_egress_age_seconds=args.max_egress_age_seconds,
            max_memory_percent=args.max_memory_percent,
            max_disk_percent=args.max_disk_percent,
        )
    except ValueError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for item in report["checks"]:
            print(f"[{'PASS' if item['ok'] else 'FAIL'}] {item['name']}: {item['detail']}")
        print(f"Summary: {report['passed']} passed, {report['failed']} failed")
        print(report["scope"])
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
