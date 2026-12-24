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
MEMBER_LIMITS = {
    "manifest.json": 1024 * 1024,
    "state.json": 64 * 1024 * 1024,
    "automation.sqlite3": MAX_MEMBER_BYTES,
}
COPY_CHUNK_BYTES = 1024 * 1024


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(COPY_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extract_member_bounded(
    archive: zipfile.ZipFile, info: zipfile.ZipInfo, target: Path, limit: int
) -> None:
    """Stream one allow-listed regular member to disk without an unbounded read."""
    if info.flag_bits & 0x1:
        raise ValueError("backup archive contains an encrypted member")
    if info.is_dir():
        raise ValueError("backup archive contains a directory member")
    mode = (info.external_attr >> 16) & 0o170000
    if mode not in (0, stat.S_IFREG):
        raise ValueError("backup archive contains a non-regular or special-file member")
    if info.file_size < 0 or info.file_size > limit:
        raise ValueError(f"backup member exceeds its {limit}-byte safety limit: {info.filename}")

    total = 0
    with archive.open(info, "r") as source, target.open("xb") as destination:
        while True:
            chunk = source.read(COPY_CHUNK_BYTES)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise ValueError(f"backup member exceeds its {limit}-byte safety limit: {info.filename}")
            destination.write(chunk)
    if total != info.file_size:
        raise ValueError(f"backup member size does not match ZIP metadata: {info.filename}")


def _open_backup_archive(path: Path):
    """Open only a regular, non-symlink backup file without blocking on FIFOs."""
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    flags = os.O_RDONLY | nofollow | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        raise ValueError("backup archive is missing or is a symlink/special file") from exc
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode):
            raise ValueError("backup archive must be a regular file, not a symlink or special file")
        if not nofollow:
            current = os.lstat(path)
            if (
                not stat.S_ISREG(current.st_mode)
                or (current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino)
            ):
                raise ValueError("backup archive path changed or is not a regular file")
        return os.fdopen(descriptor, "rb")
    except Exception:
        os.close(descriptor)
        raise


def verify_bundle(bundle: Path, work: Path) -> tuple[Path, Path]:
    with _open_backup_archive(bundle) as archive_file:
        with zipfile.ZipFile(archive_file) as archive:
            infos = archive.infolist()
            names = [info.filename for info in infos]
            if len(names) != len(EXPECTED) or set(names) != EXPECTED:
                raise ValueError("backup archive has unexpected or missing members")
    
            # Refuse a symlink/non-directory work root. Files are created exclusively
            # so a pre-existing path (including a symlink) can never be overwritten.
            try:
                work_info = work.lstat()
            except FileNotFoundError:
                work.mkdir(parents=True, exist_ok=False)
                work_info = work.lstat()
            if not stat.S_ISDIR(work_info.st_mode):
                raise ValueError("restore work path must be a real directory, not a symlink or special file")
    
            by_name = {info.filename: info for info in infos}
            for name in sorted(EXPECTED):
                _extract_member_bounded(
                    archive, by_name[name], work / name, MEMBER_LIMITS[name]
                )
    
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
    """Copy a regular, non-symlink source to a private destination-side temp file."""
    source_flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        source_fd = os.open(source, source_flags)
    except OSError as exc:
        raise ValueError("backup/restore source must be a regular non-symlink file") from exc
    try:
        source_info = os.fstat(source_fd)
        if not stat.S_ISREG(source_info.st_mode):
            raise ValueError("backup/restore source must be a regular non-symlink file")
        if not getattr(os, "O_NOFOLLOW", 0):
            current = os.lstat(source)
            if (
                not stat.S_ISREG(current.st_mode)
                or (current.st_dev, current.st_ino) != (source_info.st_dev, source_info.st_ino)
            ):
                raise ValueError("backup/restore source path changed or is not a regular file")

        descriptor, name = tempfile.mkstemp(prefix=prefix, dir=directory)
        target = Path(name)
        source_stream = os.fdopen(source_fd, "rb")
        source_fd = -1
        try:
            target_stream = os.fdopen(descriptor, "wb")
            descriptor = -1
        except Exception:
            source_stream.close()
            if descriptor >= 0:
                os.close(descriptor)
            target.unlink(missing_ok=True)
            raise
        try:
            with source_stream, target_stream:
                total = 0
                while True:
                    chunk = source_stream.read(COPY_CHUNK_BYTES)
                    if not chunk:
                        break
                    total += len(chunk)
                    target_stream.write(chunk)
                after = os.fstat(source_stream.fileno())
                signature_before = (
                    source_info.st_dev, source_info.st_ino, source_info.st_size,
                    source_info.st_mtime_ns, source_info.st_ctime_ns,
                )
                signature_after = (
                    after.st_dev, after.st_ino, after.st_size,
                    after.st_mtime_ns, after.st_ctime_ns,
                )
                if signature_before != signature_after or total != source_info.st_size:
                    raise ValueError("backup/restore source changed while being copied")
                target_stream.flush()
                os.fsync(target_stream.fileno())
            os.chmod(target, 0o600)
            return target
        except Exception:
            if descriptor >= 0:
                os.close(descriptor)
            target.unlink(missing_ok=True)
            raise
    finally:
        if source_fd >= 0:
            os.close(source_fd)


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

        for target in (database_target, state_target):
            if _validate_target(target):
                rollback[target] = _private_copy(
                    target, target.parent, f".{target.name}.rf983-rollback-"
                )
            else:
                rollback[target] = None

        try:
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
