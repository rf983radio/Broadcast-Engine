#!/usr/bin/env python3
"""Rehearse an RF983 backup restore in isolated temporary storage."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import stat
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from restore_bundle import restore_bundle


def run_recovery_drill(bundle: Path) -> dict:
    """Restore a bundle to a private temporary directory and verify the result.

    No production paths are accepted: both restore targets are created inside a
    fresh TemporaryDirectory and removed automatically when the drill finishes.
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
                "both backup stores restored into temporary storage")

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

    except (OSError, ValueError, KeyError, json.JSONDecodeError,
            zipfile.BadZipFile, sqlite3.Error):
        add("isolated_restore", False,
            "backup verification or isolated restore failed; no production target was used")

    failures = sum(not item["ok"] for item in checks)
    return {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "ok": failures == 0,
        "scope": "isolated_temporary_restore",
        "checks": checks,
        "summary": {"passed": len(checks) - failures, "failed": failures},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", help="path to an RF983 backup ZIP bundle")
    parser.add_argument("--json", action="store_true", help="print a JSON report")
    args = parser.parse_args()

    report = run_recovery_drill(Path(args.bundle))
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for item in report["checks"]:
            print(f"[{'PASS' if item['ok'] else 'FAIL'}] {item['name']}: {item['detail']}")
        print(f"Summary: {report['summary']['passed']} passed, {report['summary']['failed']} failed")
        print("Scope: isolated temporary restore; production files were not targeted.")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
