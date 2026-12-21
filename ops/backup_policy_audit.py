#!/usr/bin/env python3
"""Read-only inventory and retention-policy audit for RF983 media backups."""
from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import tarfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from media_backup import verify_media_backup

ARCHIVE_PREFIX = "rf983-media-"
ARCHIVE_SUFFIX = ".tar"
FUTURE_CLOCK_SKEW_TOLERANCE = timedelta(seconds=30)


def audit_backup_policy(
    directory: Path,
    *,
    minimum_archives: int = 1,
    maximum_age_days: int = 7,
    target_retention: int = 4,
    now: datetime | None = None,
) -> dict:
    for name, value, minimum in (
        ("minimum_archives", minimum_archives, 0),
        ("maximum_age_days", maximum_age_days, 0),
        ("target_retention", target_retention, 1),
    ):
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            raise ValueError(f"{name} must be an integer >= {minimum}")
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    current = current.astimezone(timezone.utc)
    root = Path(directory)
    checks: list[dict] = []
    archives: list[dict] = []

    if root.is_symlink():
        checks.append({"name": "backup_directory", "ok": False,
                       "detail": "backup directory must not be a symbolic link"})
        return _report(current, archives, checks, minimum_archives,
                       maximum_age_days, target_retention)
    if not root.exists() or not root.is_dir():
        checks.append({"name": "backup_directory", "ok": False,
                       "detail": "backup directory is missing or not a directory"})
        return _report(current, archives, checks, minimum_archives,
                       maximum_age_days, target_retention)

    candidates = sorted(root.glob(ARCHIVE_PREFIX + "*" + ARCHIVE_SUFFIX))
    valid_count = 0
    for path in candidates:
        item = {"name": path.name, "valid": False}
        try:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("archive is not a regular file")
            manifest = verify_media_backup(path)
            created = datetime.fromisoformat(manifest["created_at"])
            if created.tzinfo is None or created.utcoffset() is None:
                raise ValueError("archive creation timestamp has no timezone")
            created = created.astimezone(timezone.utc)
            age = current - created
            item.update({
                "valid": True,
                "bytes": info.st_size,
                "created_at": created.isoformat(),
                "age_seconds": max(0, int(age.total_seconds())),
                "file_count": manifest["file_count"],
                "total_media_bytes": manifest["total_bytes"],
                "sha256_verified": True,
            })
            # Allow small clock skew between archive creation and the audit
            # clock. Larger future timestamps remain suspicious and cannot
            # satisfy the freshness requirement.
            if age < -FUTURE_CLOCK_SKEW_TOLERANCE:
                item["warning"] = "archive_creation_time_is_in_the_future"
            elif age > timedelta(days=maximum_age_days):
                item["warning"] = "archive_is_stale"
            valid_count += 1
        except (OSError, ValueError, KeyError, TypeError, UnicodeError, tarfile.TarError):
            item["error"] = "archive_missing_invalid_or_unreadable"
        archives.append(item)

    fresh = sum(1 for item in archives if item.get("valid")
                and item.get("age_seconds", 0) <= maximum_age_days * 86400
                and item.get("warning") != "archive_creation_time_is_in_the_future")
    checks.append({
        "name": "minimum_valid_archives",
        "ok": valid_count >= minimum_archives,
        "detail": f"{valid_count} valid archive(s); minimum required: {minimum_archives}",
    })
    checks.append({
        "name": "fresh_backup_available",
        "ok": fresh > 0 if minimum_archives else True,
        "detail": f"{fresh} valid archive(s) within {maximum_age_days} day(s)",
    })
    checks.append({
        "name": "retention_target",
        "ok": valid_count >= target_retention,
        "warning": valid_count < target_retention,
        "detail": f"{valid_count} valid archive(s); retention target: {target_retention}",
    })
    invalid = sum(1 for item in archives if not item["valid"])
    checks.append({
        "name": "archive_integrity",
        "ok": invalid == 0,
        "detail": f"{invalid} invalid archive(s) out of {len(archives)} discovered",
    })
    return _report(current, archives, checks, minimum_archives,
                   maximum_age_days, target_retention)


def _report(current, archives, checks, minimum, max_age, retention):
    failed = sum(1 for check in checks if not check["ok"] and not check.get("warning"))
    warnings = (
        sum(1 for check in checks if check.get("warning"))
        + sum(1 for item in archives if item.get("warning"))
    )
    return {
        "schema_version": 1,
        "created_at": current.isoformat(),
        "ready": failed == 0,
        "summary": {
            "discovered": len(archives),
            "valid": sum(1 for item in archives if item["valid"]),
            "invalid": sum(1 for item in archives if not item["valid"]),
            "failed_checks": failed,
            "warnings": warnings,
        },
        "policy": {
            "minimum_archives": minimum,
            "maximum_age_days": max_age,
            "target_retention": retention,
        },
        "archives": archives,
        "checks": checks,
        "scope": (
            "read-only local media archive inventory and checksum/retention audit; "
            "does not create, delete, rotate, upload or restore backups"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", nargs="?", default="/var/backups/rf983/media")
    parser.add_argument("--minimum-archives", type=int, default=1)
    parser.add_argument("--maximum-age-days", type=int, default=7)
    parser.add_argument("--target-retention", type=int, default=4)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        report = audit_backup_policy(
            Path(args.directory),
            minimum_archives=args.minimum_archives,
            maximum_age_days=args.maximum_age_days,
            target_retention=args.target_retention,
        )
    except ValueError as exc:
        print(f"RF983 backup policy audit failed: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for check in report["checks"]:
            status = "WARN" if check.get("warning") else ("PASS" if check["ok"] else "FAIL")
            print(f"[{status}] {check['name']}: {check['detail']}")
        for archive in report["archives"]:
            if archive.get("warning"):
                print(f"[WARN] {archive['name']}: {archive['warning']}")
        print("Summary: " + json.dumps(report["summary"], sort_keys=True))
        print(report["scope"])
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
