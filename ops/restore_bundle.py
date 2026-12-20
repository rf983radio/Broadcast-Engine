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
MAX_MEMBER_BYTES = 2 * 1024 * 1024 * 1024


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_bundle(bundle: Path, work: Path) -> tuple[Path, Path]:
    with zipfile.ZipFile(bundle) as archive:
        infos = archive.infolist()
        names = [info.filename for info in infos]
        if len(names) != len(EXPECTED) or set(names) != EXPECTED:
            raise ValueError("backup archive has unexpected or missing members")
        if any(info.file_size > MAX_MEMBER_BYTES for info in infos):
            raise ValueError("backup member exceeds 2 GiB safety limit")
        work.mkdir(parents=True, exist_ok=True)
        # The exact allow-listed names above prevent archive path traversal.
        for name in EXPECTED:
            (work / name).write_bytes(archive.read(name))

    manifest = json.loads((work / "manifest.json").read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("format") != "rf983-backup-v1":
        raise ValueError("unsupported backup manifest")
    files = manifest.get("files")
    if not isinstance(files, dict) or set(files) != {"state.json", "automation.sqlite3"}:
        raise ValueError("unsupported or incomplete backup manifest")

    state = work / "state.json"
    database = work / "automation.sqlite3"
    value = json.loads(state.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("restored state must be a JSON object")
    for name, path in (("state.json", state), ("automation.sqlite3", database)):
        metadata = files[name]
        if not isinstance(metadata, dict):
            raise ValueError(f"invalid manifest metadata: {name}")
        # Verify content before size so changed-length tampering is reported
        # consistently as an integrity failure.
        if _digest(path) != metadata.get("sha256"):
            raise ValueError(f"checksum mismatch: {name}")
        if metadata.get("bytes") != path.stat().st_size:
            raise ValueError(f"size mismatch: {name}")

    db = sqlite3.connect(f"file:{database.resolve()}?mode=ro", uri=True)
    try:
        result = db.execute("PRAGMA quick_check").fetchone()
        if not result or result[0] != "ok":
            raise ValueError("automation database failed SQLite integrity check")
    finally:
        db.close()
    return state, database


def restore_bundle(bundle: Path, state_target: Path, database_target: Path) -> None:
    if state_target.resolve() == database_target.resolve():
        raise ValueError("state and database targets must be different files")
    state_target.parent.mkdir(parents=True, exist_ok=True)
    database_target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="rf983-restore-") as work_name:
        state, database = verify_bundle(bundle, Path(work_name))
        staged_state = state_target.with_name(state_target.name + ".restore.tmp")
        staged_db = database_target.with_name(database_target.name + ".restore.tmp")
        try:
            shutil.copyfile(state, staged_state)
            shutil.copyfile(database, staged_db)
            os.chmod(staged_state, 0o600)
            os.chmod(staged_db, 0o600)
            # Stop the service first. Each replacement is atomic, not a
            # cross-file transaction; verify the service after restoring both.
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
    parser.add_argument("--verify-only", action="store_true", help="verify archive without changing live files")
    args = parser.parse_args()
    try:
        if args.verify_only:
            with tempfile.TemporaryDirectory(prefix="rf983-verify-") as work:
                verify_bundle(Path(args.bundle), Path(work))
            print("Backup verified; no live files changed.")
        else:
            restore_bundle(Path(args.bundle), Path(args.state), Path(args.database))
            print("Backup verified and restored. Start the RF983 service and run its health checks.")
    except (OSError, ValueError, KeyError, json.JSONDecodeError, zipfile.BadZipFile, sqlite3.Error) as exc:
        print(f"Restore/verification failed: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
