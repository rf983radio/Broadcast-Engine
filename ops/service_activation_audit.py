#!/usr/bin/env python3
"""Read-only check that RF983's required boot services are enabled and running.

This is a point-in-time host audit. It never enables, starts, stops or restarts
services and does not establish public reachability or sustained uptime.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from typing import Callable

REQUIRED_SERVICES = (
    "rf983-control.service",
    "rf983-playout.service",
    "rf983-monitor.service",
    "rf983-watchdog.service",
    "icecast2.service",
    "nginx.service",
)
TIMEOUT_SECONDS = 5


def _inspect_service(
    service: str,
    *,
    runner: Callable = subprocess.run,
    systemctl: str = "systemctl",
) -> dict:
    """Inspect one fixed service name without exposing command output."""
    try:
        result = runner(
            [systemctl, "show", "--property=LoadState,ActiveState,SubState,UnitFileState",
             "--value", service],
            capture_output=True,
            text=True,
            check=False,
            timeout=TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "name": service,
            "ok": False,
            "detail": "systemd inspection unavailable (" + type(exc).__name__ + ")",
        }

    if result.returncode != 0:
        return {"name": service, "ok": False, "detail": "systemd could not inspect the required unit"}

    values = result.stdout.splitlines()
    if len(values) != 4 or any(not value.strip() for value in values):
        return {"name": service, "ok": False, "detail": "systemd returned an incomplete unit state"}

    load_state, active_state, sub_state, unit_file_state = (value.strip() for value in values)
    ok = (
        load_state == "loaded"
        and active_state == "active"
        and sub_state == "running"
        and unit_file_state == "enabled"
    )
    return {
        "name": service,
        "ok": ok,
        "detail": "enabled and running" if ok else "required unit is not both enabled and running",
    }


def audit_services(
    *,
    runner: Callable = subprocess.run,
    systemctl: str | None = None,
) -> dict:
    """Return a redacted, fail-closed activation report for fixed RF983 services."""
    executable = shutil.which("systemctl") if systemctl is None else systemctl
    if not executable:
        checks = [
            {"name": service, "ok": False, "detail": "systemctl is unavailable"}
            for service in REQUIRED_SERVICES
        ]
    else:
        checks = [
            _inspect_service(service, runner=runner, systemctl=executable)
            for service in REQUIRED_SERVICES
        ]

    failed = sum(not item["ok"] for item in checks)
    return {
        "schema_version": 1,
        "ready": failed == 0,
        "summary": {"passed": len(checks) - failed, "failed": failed, "total": len(checks)},
        "checks": checks,
        "scope": (
            "point-in-time enabled/running state of six fixed host services; "
            "read-only and does not certify public audio, routing, recovery or uptime"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    args = parser.parse_args()
    report = audit_services()
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for item in report["checks"]:
            print(f"[{'PASS' if item['ok'] else 'FAIL'}] {item['name']}: {item['detail']}")
        print(
            f"Summary: {report['summary']['passed']} passed, "
            f"{report['summary']['failed']} failed"
        )
        print(report["scope"])
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
