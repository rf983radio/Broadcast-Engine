#!/usr/bin/env python3
"""Create an integrity-checked RF983 backup bundle (JSON state + SQLite)."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sqlite_snapshot(source: Path, target: Path) -> None:
    if not source.is_file():
        raise FileNotFoundError(f"automation database not found: {source}")
    src = sqlite3.connect(f"file:{source.resolve()}?mode=ro", uri=True, timeout=15)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
        result = dst.execute("PRAGMA quick_check").fetchone()
        if not result or result[0] != "ok":
            raise RuntimeError("SQLite snapshot failed integrity check")
    finally:
        dst.close()
        src.close()


def create_bundle(state_file: Path, database_file: Path, destination: Path, keep: int = 14) -> Path:
    if keep < 1:
        raise ValueError("keep must be at least 1")
    if not state_file.is_file():
        raise FileNotFoundError(f"state file not found: {state_file}")
    try:
        state = json.loads(state_file.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("state file is not valid UTF-8 JSON") from exc
    if not isinstance(state, dict):
        raise ValueError("state file must contain a JSON object")

    destination.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = destination / f"rf983-backup-{stamp}.zip"
    with tempfile.TemporaryDirectory(prefix="rf983-snapshot-") as work:
        root = Path(work)
        state_copy = root / "state.json"
        state_copy.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.chmod(state_copy, 0o600)
        db_copy = root / "automation.sqlite3"
        _sqlite_snapshot(database_file, db_copy)
        os.chmod(db_copy, 0o600)
        manifest = {
            "format": "rf983-backup-v1",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "files": {
                "state.json": {"sha256": _sha256(state_copy), "bytes": state_copy.stat().st_size},
                "automation.sqlite3": {"sha256": _sha256(db_copy), "bytes": db_copy.stat().st_size},
            },
        }
        fd, temp_name = tempfile.mkstemp(prefix=".rf983-bundle-", suffix=".tmp", dir=destination)
        os.close(fd)
        temporary = Path(temp_name)
        try:
            with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.write(state_copy, "state.json")
                archive.write(db_copy, "automation.sqlite3")
                archive.writestr("manifest.json", json.dumps(manifest, indent=2) + "\n")
            os.chmod(temporary, 0o600)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)

    bundles = sorted(destination.glob("rf983-backup-*.zip"))
    for old in bundles[:-keep]:
        old.unlink()
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", default=os.environ.get("RF983_STATE_FILE", "/var/lib/rf983/state.json"))
    parser.add_argument("--database", default=os.environ.get("RF983_AUTOMATION_DB", "/var/lib/rf983/automation.sqlite3"))
    parser.add_argument("--destination", default=os.environ.get("RF983_BACKUP_DIR", "/var/backups/rf983"))
    parser.add_argument("--keep", type=int, default=14)
    args = parser.parse_args()
    try:
        path = create_bundle(Path(args.state), Path(args.database), Path(args.destination), args.keep)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        print(f"Backup failed: {exc}")
        return 1
    print(f"Backup created: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
