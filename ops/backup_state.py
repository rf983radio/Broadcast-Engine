#!/usr/bin/env python3
"""Create timestamped, permission-restricted backups of RF983 engine state."""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path


def backup(source: Path, destination: Path, keep: int) -> Path:
    if keep < 1:
        raise ValueError("keep must be at least 1")
    if not source.is_file():
        raise FileNotFoundError(f"state file not found: {source}")

    destination.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = destination / f"state-{stamp}.json"
    fd, temporary_name = tempfile.mkstemp(prefix=".rf983-backup-", dir=destination)
    os.close(fd)
    temporary = Path(temporary_name)
    try:
        shutil.copyfile(source, temporary)
        os.chmod(temporary, 0o600)
        # Atomic rename within the destination filesystem.
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)

    backups = sorted(destination.glob("state-????????T??????Z.json"))
    for old in backups[:-keep]:
        old.unlink()
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=os.environ.get(
        "RF983_STATE_FILE", "/var/lib/rf983/state.json"))
    parser.add_argument("--destination", default=os.environ.get(
        "RF983_BACKUP_DIR", "/var/backups/rf983"))
    parser.add_argument("--keep", type=int, default=14)
    args = parser.parse_args()
    try:
        target = backup(Path(args.source), Path(args.destination), args.keep)
    except (OSError, ValueError) as exc:
        print(f"Backup failed: {exc}", file=sys.stderr)
        return 1
    print(f"Backup created: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
