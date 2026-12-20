#!/usr/bin/env python3
"""Verify and restore an RF983 backup bundle. Stop the engine before restoring."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from pathlib import Path

EXPECTED = {"state.json", "automation.sqlite3", "manifest.json"}


def _digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_bundle(bundle: Path, work: Path) -> tuple[Path, Path]:
    with zipfile.ZipFile(bundle) as archive:
        names = archive.namelist()
        if len(names) != len(EXPECTED) or set(names) != EXPECTED:
            raise ValueError("backup archive has unexpected or missing members")
        if any(info.file_size > 2 * 1024 * 1024 * 1024 for info in archive.infolist()):
            raise ValueError("backup member exceeds 2 GiB safety limit")
        archive.extractall(work)
    manifest = json.loads((work / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("format") != "rf983-backup-v1" or set(manifest.get("files", {})) != {
        "state.json", "automation.sqlite3"
    }:
        raise ValueError("unsupported or incomplete backup manifest")
    state = work / "state.json"
    database = work / "automation.sqlite3"
    value = json.loads(state.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("restored state must be a JSON object")
    for name, path in (("state.json", state), ("automation.sqlite3", database)):
        if _digest(path) != manifest["files"][name].get("sha256"):
            raise ValueError(f"checksum mismatch: {name}")
    db = sqlite3.connect(f"file:{database.resolve()}?mode=ro", uri=True)
    try:
        result = db.execute("PRAGMA quick_check").fetchone()
        if not result or result[0] != "ok":
            raise ValueError("automation database failed SQLite integrity check")
    finally:
        db.close()
    return state, database


def restore_bundle(bundle: Path, state_target: Path, database_target: Path) -> None:
    state_target.parent.mkdir(parents=True, exist_ok=True)
    database_target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="rf983-restore-") as work_name:
        work = Path(work_name)
        state, database = verify_bundle(bundle, work)
        staged_state = state_target.with_name(state_target.name + ".restore.tmp")
        staged_db = database_target.with_name(database_target.name + ".restore.tmp")
        try:
            shutil.copyfile(state, staged_state)
            shutil.copyfile(database, staged_db)
            os.chmod(staged_state, 0o600)
            os.chmod(staged_db, 0o600)
            # Each replacement is atomic. Stop the service first to avoid open DB handles.
            os.replace(staged_db, database_target)
            os.replace(staged_state, state_target)
        finally:
            staged_state.unlink(missing_ok=True)
            staged_db.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle")
    parser.add_argument("--state", default=os.environ.get("RF983_STATE_FILE", "/var/lib/rf983/state.json"))
    parser.add_argument("--database", default=os.environ.get("RF983_AUTOMATION_DB", "/var/lib/rf983/automation.sqlite3"))
    args = parser.parse_args()
    try:
        restore_bundle(Path(args.bundle), Path(args.state), Path(args.database))
    except (OSError, ValueError, KeyError, json.JSONDecodeError, zipfile.BadZipFile, sqlite3.Error) as exc:
        print(f"Restore failed: {exc}")
        return 1
    print("Backup verified and restored. Start the RF983 service and run its health checks.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
