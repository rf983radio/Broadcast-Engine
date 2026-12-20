#!/usr/bin/env python3
"""Fail-closed static audit of RF983 systemd service and backup timer units."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Iterable

UNIT_NAMES = (
    "rf983-control.service",
    "rf983-playout.service",
    "rf983-monitor.service",
    "rf983-watchdog.service",
    "rf983-backup.service",
    "rf983-backup.timer",
)
SERVICE_NAMES = UNIT_NAMES[:-1]
COMMON_SERVICE = {
    "User": "rf983",
    "Group": "rf983",
    "NoNewPrivileges": "true",
    "PrivateTmp": "true",
    "ProtectSystem": "strict",
    "ProtectHome": "true",
    "UMask": "0077",
}
REQUIRED_RESTART = {
    "rf983-control.service": "on-failure",
    "rf983-playout.service": "on-failure",
    "rf983-monitor.service": "always",
    "rf983-watchdog.service": "always",
}


def parse_unit(text: str) -> dict[str, dict[str, list[str]]]:
    """Parse the simple key/value subset used by RF983 units."""
    sections: dict[str, dict[str, list[str]]] = {}
    current = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1]
            sections.setdefault(current, {})
            continue
        if current is None or "=" not in line:
            continue
        key, value = line.split("=", 1)
        sections[current].setdefault(key.strip(), []).append(value.strip())
    return sections


def _last(section: dict[str, list[str]], key: str) -> str | None:
    values = section.get(key, [])
    return values[-1] if values else None


def audit_units(unit_dir: str | Path) -> dict:
    root = Path(unit_dir)
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    parsed: dict[str, dict] = {}
    for name in UNIT_NAMES:
        path = root / name
        try:
            content = path.read_text(encoding="utf-8")
            parsed[name] = parse_unit(content)
            add(f"present_{name}", True, f"{name} is readable")
        except (OSError, UnicodeError):
            add(f"present_{name}", False, f"{name} is missing or unreadable")

    for name in SERVICE_NAMES:
        sections = parsed.get(name)
        if sections is None:
            continue
        service = sections.get("Service", {})
        for key, expected in COMMON_SERVICE.items():
            actual = _last(service, key)
            add(f"{name}_{key}", actual == expected,
                f"{key}={actual!r}; expected {expected!r}")
        if name in REQUIRED_RESTART:
            restart = _last(service, "Restart")
            expected_restart = REQUIRED_RESTART[name]
            add(f"{name}_Restart", restart == expected_restart,
                f"Restart={restart!r}; expected {expected_restart!r}")
        start = _last(service, "ExecStart")
        add(f"{name}_ExecStart", bool(start and start.startswith("/usr/bin/python3 ")),
            "ExecStart uses the system Python interpreter" if start and start.startswith("/usr/bin/python3 ")
            else "ExecStart must invoke /usr/bin/python3 with an absolute script path")
        if name != "rf983-backup.service":
            writable = service.get("ReadWritePaths", [])
            allowed = {"/var/lib/rf983"}
            if name == "rf983-watchdog.service":
                allowed.add("/var/log/rf983")
            actual_paths = [p for value in writable for p in value.split()]
            add(f"{name}_state_write_scope",
                bool(actual_paths) and all(p in allowed for p in actual_paths)
                and "/var/lib/rf983" in actual_paths,
                "writable paths match the service-specific RF983 state/log allowlist"
                if actual_paths else "explicit RF983 ReadWritePaths are required")
        else:
            ro = service.get("ReadOnlyPaths", [])
            rw = service.get("ReadWritePaths", [])
            read_paths = [p for value in ro for p in value.split()]
            write_paths = [p for value in rw for p in value.split()]
            add("backup_state_read_only", "/var/lib/rf983" in read_paths,
                "backup reads state through a read-only mount" if read_paths else "backup must declare state read-only")
            add("backup_destination_write_only",
                bool(write_paths) and write_paths == ["/var/backups/rf983"],
                "backup writes only to the dedicated backup directory"
                if write_paths == ["/var/backups/rf983"]
                else "backup writable paths must be limited to /var/backups/rf983")

    timer = parsed.get("rf983-backup.timer")
    if timer is not None:
        section = timer.get("Timer", {})
        persistent = _last(section, "Persistent")
        add("backup_timer_persistent", persistent == "true",
            f"Persistent={persistent!r}; expected 'true'")
        calendar = _last(section, "OnCalendar")
        add("backup_timer_calendar", bool(calendar),
            "backup timer has an OnCalendar schedule" if calendar else "OnCalendar schedule is missing")
        target = _last(section, "Unit")
        add("backup_timer_target", target == "rf983-backup.service",
            f"Unit={target!r}; expected 'rf983-backup.service'")

    failed = sum(not item["ok"] for item in checks)
    return {
        "schema_version": 1,
        "ready": failed == 0,
        "passed": len(checks) - failed,
        "failed": failed,
        "checks": checks,
        "scope": "static unit-file audit only; does not inspect a running host or certify service health",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--unit-dir", default="/etc/systemd/system",
                        help="directory containing installed RF983 unit files")
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    args = parser.parse_args()
    report = audit_units(args.unit_dir)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for item in report["checks"]:
            print(f"[{'PASS' if item['ok'] else 'FAIL'}] {item['name']}: {item['detail']}")
        print(f"Summary: {report['passed']} passed, {report['failed']} failed")
        print(report["scope"])
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
