#!/usr/bin/env python3
"""Read-only audit of the live RF983 systemd service and timer state."""
from __future__ import annotations

import subprocess
from typing import Callable

REQUIRED_ACTIVE = (
    "rf983-control.service",
    "rf983-playout.service",
    "rf983-monitor.service",
    "rf983-watchdog.service",
    "rf983-backup.timer",
    "rf983-media-backup.timer",
)


def audit_runtime_services(
    runner: Callable = subprocess.run,
    *,
    timeout: float = 5.0,
) -> dict:
    """Require the four long-running services and both backup timers active/enabled.

    Only systemctl exit codes are used. Command output is deliberately discarded
    so environment values, unit contents, and credentials cannot enter reports.
    """
    checks = []

    def check(unit: str, operation: str) -> None:
        try:
            result = runner(
                ["systemctl", operation, "--quiet", unit],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout,
                check=False,
            )
            ok = result.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        if ok:
            detail = f"{unit} is {operation.removeprefix('is-')}"
        else:
            detail = f"{unit} is not {operation.removeprefix('is-')} or systemd could not be queried"
        checks.append({"name": f"{unit}_{operation}", "ok": ok, "detail": detail})

    for unit in REQUIRED_ACTIVE:
        check(unit, "is-active")
        check(unit, "is-enabled")

    failed = sum(not item["ok"] for item in checks)
    return {
        "schema_version": 1,
        "ready": failed == 0,
        "passed": len(checks) - failed,
        "failed": failed,
        "checks": checks,
        "scope": (
            "read-only systemd state snapshot; does not start, stop, enable, "
            "or restart units and does not verify public audio or uptime"
        ),
    }
