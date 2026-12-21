#!/usr/bin/env python3
"""Fail-closed static audit of RF983 systemd services and operational timers."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

UNIT_NAMES = (
    "rf983-control.service",
    "rf983-playout.service",
    "rf983-monitor.service",
    "rf983-watchdog.service",
    "rf983-backup.service",
    "rf983-backup.timer",
    "rf983-media-backup.service",
    "rf983-media-backup.timer",
    "rf983-egress.service",
    "rf983-egress.timer",
)
SERVICE_NAMES = tuple(name for name in UNIT_NAMES if name.endswith(".service"))
TIMER_TARGETS = {
    "rf983-backup.timer": "rf983-backup.service",
    "rf983-media-backup.timer": "rf983-media-backup.service",
    "rf983-egress.timer": "rf983-egress.service",
}
ONE_SHOT_DESTINATIONS = {
    "rf983-backup.service": {
        "source": "/var/lib/rf983",
        "destination": "/var/backups/rf983",
    },
    "rf983-media-backup.service": {
        "source": "/var/lib/rf983/media",
        "destination": "/var/backups/rf983/media",
    },
}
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

REQUIRED_NOTIFY = {
    "rf983-playout.service": {
        "Type": "notify",
        "NotifyAccess": "main",
        "WatchdogSec": "30s",
    },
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


def _paths(section: dict[str, list[str]], key: str) -> list[str]:
    return [path for value in section.get(key, []) for path in value.split()]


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
        for key, expected in REQUIRED_NOTIFY.get(name, {}).items():
            actual = _last(service, key)
            add(f"{name}_{key}", actual == expected,
                f"{key}={actual!r}; expected {expected!r}")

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
        start_ok = bool(start and start.startswith("/usr/bin/python3 ")
                        and len(start.split()) >= 2 and start.split()[1].startswith("/"))
        add(f"{name}_ExecStart", start_ok,
            "ExecStart uses system Python and an absolute script path" if start_ok
            else "ExecStart must invoke /usr/bin/python3 with an absolute script path")

        if name in ONE_SHOT_DESTINATIONS:
            policy = ONE_SHOT_DESTINATIONS[name]
            read_paths = _paths(service, "ReadOnlyPaths")
            write_paths = _paths(service, "ReadWritePaths")
            add(f"{name}_source_read_only", policy["source"] in read_paths,
                f"source {policy['source']} is explicitly read-only"
                if policy["source"] in read_paths
                else f"ReadOnlyPaths must include {policy['source']}")
            add(f"{name}_destination_write_only",
                bool(write_paths) and write_paths == [policy["destination"]],
                f"writes only to {policy['destination']}"
                if write_paths == [policy["destination"]]
                else f"ReadWritePaths must contain only {policy['destination']}")
        else:
            allowed = {"/var/lib/rf983"}
            if name == "rf983-watchdog.service":
                allowed.add("/var/log/rf983")
            actual_paths = _paths(service, "ReadWritePaths")
            add(f"{name}_state_write_scope",
                bool(actual_paths) and all(path in allowed for path in actual_paths)
                and "/var/lib/rf983" in actual_paths,
                "writable paths match the service-specific RF983 state/log allowlist"
                if actual_paths else "explicit RF983 ReadWritePaths are required")

    for timer_name, expected_target in TIMER_TARGETS.items():
        timer = parsed.get(timer_name)
        if timer is None:
            continue
        section = timer.get("Timer", {})
        persistent = _last(section, "Persistent")
        add(f"{timer_name}_persistent", persistent == "true",
            f"Persistent={persistent!r}; expected 'true'")
        calendar = _last(section, "OnCalendar")
        add(f"{timer_name}_calendar", bool(calendar),
            "timer has an OnCalendar schedule" if calendar else "OnCalendar schedule is missing")
        target = _last(section, "Unit")
        add(f"{timer_name}_target", target == expected_target,
            f"Unit={target!r}; expected {expected_target!r}")

    failed = sum(not item["ok"] for item in checks)
    return {
        "schema_version": 2,
        "ready": failed == 0,
        "passed": len(checks) - failed,
        "failed": failed,
        "checks": checks,
        "scope": (
            "static audit of all ten RF983 service/timer unit files only; "
            "does not inspect a running host or certify service health"
        ),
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
