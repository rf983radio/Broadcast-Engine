#!/usr/bin/env python3
"""Collect a private, read-only RF983 Cloud host resource and service snapshot.

This tool uses only the Python standard library and Linux procfs/systemd. It
never changes services, opens network connections, reads environment secrets,
or records interface addresses.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

DEFAULT_SERVICES = (
    "nginx.service",
    "icecast2.service",
    "rf983-control.service",
    "rf983-playout.service",
    "rf983-monitor.service",
    "rf983-watchdog.service",
)


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return ""


def read_cpu(proc_root: str | Path = "/proc") -> dict:
    """Return cumulative Linux CPU time counters; consumers can derive deltas."""
    for line in _read_text(Path(proc_root) / "stat").splitlines():
        parts = line.split()
        if parts and parts[0] == "cpu":
            try:
                return {
                    "available": True,
                    "time_counters": [int(value) for value in parts[1:]],
                    "counter_unit": "USER_HZ (kernel clock ticks)",
                }
            except ValueError:
                return {"available": False}
    return {"available": False}


def read_cpu(proc_root: str | Path = "/proc") -> dict:
    """Return cumulative Linux CPU time counters; consumers can derive deltas."""
    for line in _read_text(Path(proc_root) / "stat").splitlines():
        parts = line.split()
        if parts and parts[0] == "cpu":
            try:
                return {
                    "available": True,
                    "time_counters": [int(value) for value in parts[1:]],
                    "counter_unit": "USER_HZ (kernel clock ticks)",
                }
            except ValueError:
                return {"available": False}
    return {"available": False}


def read_memory(proc_root: str | Path = "/proc") -> dict:
    values: dict[str, int] = {}
    for line in _read_text(Path(proc_root) / "meminfo").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].endswith(":"):
            try:
                values[parts[0][:-1]] = int(parts[1]) * 1024
            except ValueError:
                continue
    total = values.get("MemTotal")
    available = values.get("MemAvailable")
    if available is None and total is not None:
        available = sum(values.get(key, 0) for key in
                        ("MemFree", "Buffers", "Cached", "SReclaimable"))
    if total is None or available is None:
        return {"available": False}
    used = max(0, total - available)
    return {
        "available": True,
        "total_bytes": total,
        "available_bytes": available,
        "used_bytes": used,
        "used_percent": round((used / total) * 100, 1) if total else 0.0,
    }


def read_network(proc_root: str | Path = "/proc") -> dict:
    raw = _read_text(Path(proc_root) / "net" / "dev")
    interfaces: dict[str, dict[str, int]] = {}
    for line in raw.splitlines()[2:]:
        if ":" not in line:
            continue
        name, counters = line.split(":", 1)
        fields = counters.split()
        if len(fields) < 9:
            continue
        try:
            interfaces[name.strip()] = {
                "rx_bytes": int(fields[0]),
                "rx_packets": int(fields[1]),
                "tx_bytes": int(fields[8]),
                "tx_packets": int(fields[9]),
            }
        except (ValueError, IndexError):
            continue
    return {"available": bool(interfaces), "interfaces": interfaces}


def service_state(unit: str, run: Callable = subprocess.run) -> str:
    try:
        result = run(
            ["systemctl", "is-active", unit],
            capture_output=True, text=True, check=False, timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    value = (result.stdout or "").strip().lower()
    if value in {"active", "inactive", "failed", "activating", "deactivating"}:
        return value
    if result.returncode == 4:
        return "not-found"
    return "unknown"


def collect_snapshot(
    *,
    proc_root: str | Path = "/proc",
    disk_path: str | Path = "/var/lib/rf983",
    services: tuple[str, ...] = DEFAULT_SERVICES,
    run: Callable = subprocess.run,
    now: datetime | None = None,
) -> dict:
    proc = Path(proc_root)
    load_parts = _read_text(proc / "loadavg").split()
    try:
        load = [float(item) for item in load_parts[:3]]
    except ValueError:
        load = []
    try:
        disk = shutil.disk_usage(disk_path)
        disk_report = {
            "available": True,
            "path": str(disk_path),
            "total_bytes": disk.total,
            "used_bytes": disk.used,
            "free_bytes": disk.free,
            "used_percent": round((disk.used / disk.total) * 100, 1)
            if disk.total else 0.0,
        }
    except OSError:
        disk_report = {"available": False, "path": str(disk_path)}

    service_report = {unit: service_state(unit, run=run) for unit in services}
    memory = read_memory(proc)
    network = read_network(proc)
    warnings: list[str] = []
    if memory.get("available") and memory["used_percent"] >= 90:
        warnings.append("memory_usage_high")
    if disk_report.get("available") and disk_report["used_percent"] >= 85:
        warnings.append("disk_usage_high")
    if any(state in {"failed", "not-found", "unknown"} for state in service_report.values()):
        warnings.append("service_state_problem")
    if not memory.get("available"):
        warnings.append("memory_metrics_unavailable")
    if not disk_report.get("available"):
        warnings.append("disk_metrics_unavailable")
    if not network.get("available"):
        warnings.append("network_metrics_unavailable")

    timestamp = now or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return {
        "schema_version": 1,
        "checked_at": timestamp.astimezone(timezone.utc).isoformat(),
        "host": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "cpu_count": os.cpu_count(),
        },
        "cpu": {"load_1m_5m_15m": load},
        "memory": memory,
        "disk": disk_report,
        "network": network,
        "services": service_report,
        "warnings": sorted(set(warnings)),
        "scope": (
            "read-only local snapshot; no public reachability, audio decode, "
            "capacity, external alert delivery or uptime is established"
        ),
    }


def write_snapshot(path: str | Path, snapshot: dict) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent
    )
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(snapshot, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
        os.chmod(destination, 0o600)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--proc-root", default="/proc")
    parser.add_argument("--disk-path", default="/var/lib/rf983")
    parser.add_argument("--output", help="write a private mode-0600 JSON snapshot")
    parser.add_argument("--json", action="store_true", help="print JSON to stdout")
    args = parser.parse_args()
    snapshot = collect_snapshot(proc_root=args.proc_root, disk_path=args.disk_path)
    if args.output:
        write_snapshot(args.output, snapshot)
    if args.json or not args.output:
        print(json.dumps(snapshot, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
