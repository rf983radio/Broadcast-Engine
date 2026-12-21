#!/usr/bin/env python3
"""Rehearse an RF983 state, database and optional media restore in isolated storage."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import stat
import tarfile
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from media_backup import restore_media_backup, verify_media_backup
from restore_bundle import restore_bundle


def _verify_restored_media(root: Path, manifest: dict) -> tuple[bool, str]:
    entries = manifest["files"]
    total = 0
    for item in entries:
        relative = Path(*item["path"].split("/")[1:])
        restored = root / relative
        if restored.is_symlink() or not restored.is_file():
            return False, f"restored media file is missing or unsafe: {relative.as_posix()}"
        digest = hashlib.sha256()
        size = 0
        with restored.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
                size += len(chunk)
        if size != item["bytes"] or digest.hexdigest() != item["sha256"]:
            return False, f"restored media integrity mismatch: {relative.as_posix()}"
        total += size
    if len(entries) != manifest["file_count"] or total != manifest["total_bytes"]:
        return False, "restored media totals do not match the verified manifest"
    return True, f"restored and re-hashed {len(entries)} media files ({total} bytes)"


def run_recovery_drill(bundle: Path, media_bundle: Path | None = None) -> dict:
    """Restore backup artifacts beneath a private temporary directory only.

    The state/database ZIP is always tested. When supplied, the separate media
    TAR is also verified, restored into a new temporary directory, and hashed
    again after extraction. No production path is accepted by this interface.
    """
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    try:
        with tempfile.TemporaryDirectory(prefix="rf983-recovery-drill-") as work_name:
            work = Path(work_name)
            state_target = work / "restored-state.json"
            database_target = work / "restored-automation.sqlite3"

            restore_bundle(Path(bundle), state_target, database_target)
            add("isolated_restore", state_target.is_file() and database_target.is_file(),
                "state and database restored into temporary storage")

            state = json.loads(state_target.read_text(encoding="utf-8"))
            state_ok = isinstance(state, dict)
            add("restored_state_json", state_ok,
                "restored state is a valid JSON object" if state_ok
                else "restored state is not a JSON object")

            db = sqlite3.connect(f"file:{database_target.resolve()}?mode=ro", uri=True, timeout=10)
            try:
                result = db.execute("PRAGMA quick_check").fetchone()
                db_ok = bool(result and result[0] == "ok")
            finally:
                db.close()
            add("restored_sqlite_integrity", db_ok,
                "restored database passed SQLite quick_check" if db_ok
                else "restored database failed SQLite quick_check")

            if os.name == "posix":
                state_mode = stat.S_IMODE(state_target.stat().st_mode)
                database_mode = stat.S_IMODE(database_target.stat().st_mode)
                private = (state_mode & 0o077) == 0 and (database_mode & 0o077) == 0
                add("restored_file_permissions", private,
                    "restored files are owner-only" if private
                    else "restored files have group or world permissions")
            else:
                add("restored_file_permissions", True,
                    "POSIX permission check is not applicable on this platform")

            if media_bundle is not None:
                media_target = work / "restored-media"
                manifest = verify_media_backup(Path(media_bundle))
                restore_media_backup(Path(media_bundle), media_target)
                media_ok, detail = _verify_restored_media(media_target, manifest)
                add("isolated_media_restore", media_ok, detail)

    except (OSError, ValueError, KeyError, json.JSONDecodeError,
            zipfile.BadZipFile, sqlite3.Error, tarfile.TarError):
        failed_name = "isolated_media_restore" if media_bundle is not None else "isolated_restore"
        add(failed_name, False,
            "backup verification or isolated restore failed; no production target was used")

    failures = sum(not item["ok"] for item in checks)
    scope = "isolated_state_database_media_restore" if media_bundle is not None else "isolated_temporary_restore"
    return {
        "schema_version": 2 if media_bundle is not None else 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "ok": failures == 0,
        "scope": scope,
        "checks": checks,
        "summary": {"passed": len(checks) - failures, "failed": failures},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", help="path to the RF983 state/database backup ZIP")
    parser.add_argument("--media-bundle", help="optional RF983 media backup TAR to restore and verify too")
    parser.add_argument("--json", action="store_true", help="print a JSON report")
    args = parser.parse_args()

    report = run_recovery_drill(Path(args.bundle), Path(args.media_bundle) if args.media_bundle else None)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for item in report["checks"]:
            print(f"[{'PASS' if item['ok'] else 'FAIL'}] {item['name']}: {item['detail']}")
        print(f"Summary: {report['summary']['passed']} passed, {report['summary']['failed']} failed")
        print(f"Scope: {report['scope']}; production files were not targeted.")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
