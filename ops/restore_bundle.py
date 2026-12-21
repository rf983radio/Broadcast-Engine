#!/usr/bin/env python3
"""Verify and restore an RF983 backup bundle. Stop the engine before restoring."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import stat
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


def _private_copy(source: Path, directory: Path, prefix: str) -> Path:
    """Copy a file to a private temporary file on the destination filesystem."""
    descriptor, name = tempfile.mkstemp(prefix=prefix, dir=directory)
    target = Path(name)
    try:
        with source.open("rb") as source_stream, os.fdopen(descriptor, "wb") as target_stream:
            shutil.copyfileobj(source_stream, target_stream, length=1024 * 1024)
            target_stream.flush()
            os.fsync(target_stream.fileno())
        os.chmod(target, 0o600)
        return target
    except Exception:
        try:
            os.close(descriptor)
        except OSError:
            pass
        target.unlink(missing_ok=True)
        raise


def _sync_directory(directory: Path) -> None:
    """Persist directory-entry changes where directory fsync is supported."""
    if os.name != "posix":
        return
    descriptor = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _validate_target(target: Path) -> bool:
    """Reject special files and symlinks; return whether a regular file exists."""
    try:
        metadata = target.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(metadata.st_mode):
        raise ValueError(f"restore target must be a regular file, not a symlink or special file: {target.name}")
    return True


def restore_bundle(bundle: Path, state_target: Path, database_target: Path) -> None:
    if state_target.resolve() == database_target.resolve():
        raise ValueError("state and database targets must be different files")
    state_target.parent.mkdir(parents=True, exist_ok=True)
    database_target.parent.mkdir(parents=True, exist_ok=True)
    staged: dict[Path, Path] = {}
    rollback: dict[Path, Path | None] = {}
    replaced: list[Path] = []
    keep_recovery_copies = False
    try:
        with tempfile.TemporaryDirectory(prefix="rf983-restore-") as work_name:
            state, database = verify_bundle(bundle, Path(work_name))
            staged[state_target] = _private_copy(
                state, state_target.parent, f".{state_target.name}.rf983-stage-"
            )
            staged[database_target] = _private_copy(
                database, database_target.parent, f".{database_target.name}.rf983-stage-"
            )

        # Preserve the previous files before the first live replacement. These
        # private copies let us roll back if a later replacement fails.
        for target in (database_target, state_target):
            if _validate_target(target):
                rollback[target] = _private_copy(
                    target, target.parent, f".{target.name}.rf983-rollback-"
                )
            else:
                rollback[target] = None

        try:
            # Replace the database first, then state. The service must remain
            # stopped throughout this operation.
            for target in (database_target, state_target):
                os.replace(staged[target], target)
                staged.pop(target, None)
                replaced.append(target)
            _sync_directory(database_target.parent)
            if state_target.parent != database_target.parent:
                _sync_directory(state_target.parent)
        except Exception as restore_error:
            rollback_errors: list[str] = []
            for target in reversed(replaced):
                previous = rollback.get(target)
                try:
                    if previous is None:
                        target.unlink(missing_ok=True)
                    else:
                        os.replace(previous, target)
                    rollback[target] = None
                except OSError:
                    retained = (
                        str(previous) if previous is not None and previous.exists()
                        else "no usable recovery copy remains"
                    )
                    rollback_errors.append(f"{target.name} (recovery copy: {retained})")
                    continue
                try:
                    _sync_directory(target.parent)
                except OSError as sync_error:
                    rollback_errors.append(
                        f"{target.name} (original restored but directory sync failed: "
                        f"{type(sync_error).__name__})"
                    )
            if rollback_errors:
                keep_recovery_copies = True
                retained_paths = [
                    str(path) for target, path in rollback.items()
                    if target in replaced and path is not None and path.exists()
                ]
                detail = "; retained recovery copies: " + ", ".join(retained_paths) if retained_paths else ""
                raise RuntimeError(
                    "restore failed and automatic rollback was incomplete: "
                    + "; ".join(rollback_errors) + detail
                ) from restore_error
            raise

    finally:
        for temporary in staged.values():
            temporary.unlink(missing_ok=True)
        if keep_recovery_copies:
            retained = {
                path for target, path in rollback.items()
                if target in replaced and path is not None and path.exists()
            }
            for temporary in rollback.values():
                if temporary is not None and temporary not in retained:
                    temporary.unlink(missing_ok=True)
        else:
            for temporary in rollback.values():
                if temporary is not None:
                    temporary.unlink(missing_ok=True)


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
    except (OSError, ValueError, KeyError, json.JSONDecodeError, zipfile.BadZipFile, sqlite3.Error, RuntimeError) as exc:
        print(f"Restore/verification failed: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
