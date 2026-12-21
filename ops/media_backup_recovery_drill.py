#!/usr/bin/env python3
"""Rehearse an RF983 media archive restore in isolated temporary storage."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import tempfile
import tarfile
from datetime import datetime, timezone
from pathlib import Path

from media_backup import restore_media_backup, verify_media_backup


def _digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def run_media_recovery_drill(bundle: Path) -> dict:
    """Verify and restore an archive only inside a fresh temporary directory.

    The caller cannot supply a restore destination. The temporary tree is
    removed automatically, so this command never targets the production
    media root or changes the source archive.
    """
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    try:
        manifest = verify_media_backup(Path(bundle))
        add("archive_integrity", True,
            "archive manifest, member paths, sizes and SHA-256 checksums verified")

        with tempfile.TemporaryDirectory(prefix="rf983-media-recovery-drill-") as work_name:
            target = Path(work_name) / "restored-media"
            restore_media_backup(Path(bundle), target)

            expected = {
                item["path"].removeprefix("media/"): item
                for item in manifest["files"]
            }
            restored = sorted(path for path in target.rglob("*") if path.is_file())
            actual_names = {path.relative_to(target).as_posix() for path in restored}
            add("restored_file_inventory", actual_names == set(expected),
                "restored file inventory exactly matches the verified manifest"
                if actual_names == set(expected) else
                "restored file inventory does not match the verified manifest")

            checksums_ok = actual_names == set(expected)
            if checksums_ok:
                for path in restored:
                    item = expected[path.relative_to(target).as_posix()]
                    if path.stat().st_size != item["bytes"] or _digest(path) != item["sha256"]:
                        checksums_ok = False
                        break
            add("restored_content_checksums", checksums_ok,
                "every restored file matches its manifest size and SHA-256"
                if checksums_ok else "one or more restored files differ from the manifest")

            if os.name == "posix":
                root_mode = stat.S_IMODE(target.stat().st_mode)
                files_private = all(
                    (stat.S_IMODE(path.stat().st_mode) & 0o027) == 0
                    for path in restored
                )
                safe_modes = (root_mode & 0o027) == 0 and files_private
                add("restored_permissions", safe_modes,
                    "restore directory and files deny group-write and all world access"
                    if safe_modes else "restored media permissions are too broad")
            else:
                add("restored_permissions", True,
                    "POSIX permission check is not applicable on this platform")

        add("isolated_cleanup", True,
            "temporary restore tree was removed; production media was not targeted")

    except (OSError, ValueError, KeyError, TypeError, tarfile.TarError):
        add("archive_restore", False,
            "archive verification or isolated restore failed; no production target was used")

    failed = sum(not item["ok"] for item in checks)
    return {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "ok": failed == 0,
        "scope": "isolated_temporary_media_restore",
        "checks": checks,
        "summary": {"passed": len(checks) - failed, "failed": failed},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", help="path to an RF983 media backup TAR archive")
    parser.add_argument("--json", action="store_true", help="print a JSON report")
    args = parser.parse_args()

    report = run_media_recovery_drill(Path(args.bundle))
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for item in report["checks"]:
            print(f"[{'PASS' if item['ok'] else 'FAIL'}] {item['name']}: {item['detail']}")
        print(f"Summary: {report['summary']['passed']} passed, {report['summary']['failed']} failed")
        print("Scope: isolated temporary restore; production media was not targeted.")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
