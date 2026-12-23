#!/usr/bin/env python3
"""Read-only RF983 persistent-storage layout and capacity audit.

Checks expected data, media, database and backup locations without creating
directories, changing permissions, opening media, or modifying data.
"""
from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from pathlib import Path
from typing import Mapping

DEFAULTS = {
    "data": "/var/lib/rf983",
    "media": "/var/lib/rf983/media",
    "database": "/var/lib/rf983/automation.sqlite3",
    "backups": "/var/backups/rf983",
    "media_backups": "/var/backups/rf983/media",
}


def _has_symlink_component(path: Path) -> bool:
    absolute = Path(os.path.abspath(path))
    current = Path(absolute.anchor)
    for part in absolute.parts[1:]:
        current = current / part
        try:
            if current.is_symlink():
                return True
        except OSError:
            return True
    return False


def audit_storage_layout(
    paths: Mapping[str, str | Path] | None = None,
    *,
    min_free_bytes: int = 1024**3,
    require_separate_backups: bool = False,
) -> dict:
    if isinstance(min_free_bytes, bool) or not isinstance(min_free_bytes, int) or min_free_bytes < 0:
        raise ValueError("minimum free bytes must be a non-negative integer")
    if not isinstance(require_separate_backups, bool):
        raise ValueError("separate-backup requirement must be boolean")
    configured = dict(DEFAULTS)
    if paths:
        unknown = set(paths) - set(DEFAULTS)
        if unknown:
            raise ValueError("unknown storage roles: " + ", ".join(sorted(unknown)))
        configured.update({key: str(value) for key, value in paths.items()})

    roles = {
        "data": Path(configured["data"]),
        "media": Path(configured["media"]),
        "database_parent": Path(configured["database"]).parent,
        "backups": Path(configured["backups"]),
        "media_backups": Path(configured["media_backups"]),
    }
    checks: list[dict] = []
    reports: dict[str, dict] = {}
    devices: dict[str, int] = {}

    for role, path in roles.items():
        problems: list[str] = []
        if _has_symlink_component(path):
            problems.append("path_contains_symbolic_link")
        try:
            info = path.stat()
            if not stat.S_ISDIR(info.st_mode):
                problems.append("not_a_directory")
            else:
                usage = os.statvfs(path)
                free_bytes = usage.f_bavail * usage.f_frsize
                devices[role] = info.st_dev
                if free_bytes < min_free_bytes:
                    problems.append("free_space_below_minimum")
                reports[role] = {
                    "path": str(path),
                    "resolved_path": str(path.resolve()),
                    "mode": format(stat.S_IMODE(info.st_mode), "04o"),
                    "owner_uid": info.st_uid,
                    "group_gid": info.st_gid,
                    "device_id": info.st_dev,
                    "free_bytes": free_bytes,
                    "total_bytes": usage.f_blocks * usage.f_frsize,
                }
        except OSError:
            problems.append("directory_unavailable")
        checks.append({"name": role, "ok": not problems, "path": str(path), "problems": problems})

    database = Path(configured["database"])
    database_problems: list[str] = []
    if _has_symlink_component(database):
        database_problems.append("database_path_contains_symbolic_link")
    if database.exists():
        try:
            info = database.lstat()
            if not stat.S_ISREG(info.st_mode):
                database_problems.append("database_not_regular_file")
            else:
                reports["database"] = {
                    "path": str(database),
                    "mode": format(stat.S_IMODE(info.st_mode), "04o"),
                    "owner_uid": info.st_uid,
                    "group_gid": info.st_gid,
                    "bytes": info.st_size,
                }
        except OSError:
            database_problems.append("database_unavailable")
    checks.append({
        "name": "database_file", "ok": not database_problems,
        "path": str(database), "problems": database_problems,
        "detail": "existing regular file" if database.exists()
        else "not created yet; parent directory checked",
    })

    for left, right in (("data", "backups"), ("media", "media_backups")):
        if left in reports and right in reports and devices[left] == devices[right]:
            checks.append({
                "name": f"{left}_backup_filesystem_separation",
                "ok": not require_separate_backups, "warning": not require_separate_backups,
                "detail": ("backup and source share a filesystem; strict launch acceptance requires separate filesystems" if require_separate_backups else "backup and source currently share a filesystem; host loss can affect both"),
            })

    failed = sum(1 for item in checks if not item["ok"])
    warnings = sum(1 for item in checks if item.get("warning"))
    return {
        "schema_version": 1, "ready": failed == 0, "failed": failed,
        "warnings": warnings, "minimum_free_bytes": min_free_bytes,
        "separate_backup_filesystems_required": require_separate_backups,
        "storage": reports, "checks": checks,
        "scope": (
            "read-only local path, permission metadata and free-capacity audit; "
            "does not create storage, test write access, verify backup contents, "
            "or establish off-host disaster recovery"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for role, default in DEFAULTS.items():
        parser.add_argument("--" + role.replace("_", "-"), default=default)
    parser.add_argument("--min-free-bytes", type=int, default=1024**3)
    parser.add_argument("--require-separated-backups", action="store_true", help="fail if state or media backups share a filesystem with their source")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    paths = {role: getattr(args, role) for role in DEFAULTS}
    try:
        report = audit_storage_layout(paths, min_free_bytes=args.min_free_bytes, require_separate_backups=args.require_separated_backups)
    except ValueError as exc:
        print(f"RF983 storage audit failed: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for item in report["checks"]:
            status = "WARN" if item.get("warning") else ("PASS" if item["ok"] else "FAIL")
            detail = item.get("detail") or ", ".join(item.get("problems", [])) or item.get("path", "ok")
            print(f"[{status}] {item['name']}: {detail}")
        print(f"Summary: {report['failed']} failed check(s), {report['warnings']} warning(s)")
        print(report["scope"])
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
