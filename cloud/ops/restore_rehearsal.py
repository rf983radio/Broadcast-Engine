#!/usr/bin/env python3
"""Verify and safely stage an RF983 CLOUD backup for an isolated restore rehearsal.

This tool never connects to Docker, imports SQL, changes Nextcloud, or restores in place.
It creates a new private staging directory containing the verified SQL dump and a
normalized extraction of the Nextcloud archive for an operator-controlled test instance.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import tarfile
import time
import zlib

REQUIRED_FILES = {"database.sql", "nextcloud-files.tar.gz"}
OPTIONAL_FILES = {"control-api-audit.jsonl"}
METADATA_FILES = {"README.txt"}
EXPECTED_ROOTS = {"config", "data", "custom_apps", "themes"}
MAX_MANIFEST_BYTES = 64 * 1024
MAX_SQL_BYTES = 32 * 1024**3
MAX_ARCHIVE_BYTES = 128 * 1024**3
MAX_UNPACKED_BYTES = 256 * 1024**3
MAX_MEMBER_BYTES = 32 * 1024**3
MAX_MEMBERS = 250_000
CHUNK_BYTES = 1024 * 1024


class BackupError(ValueError):
    """A backup is unsafe, incomplete, stale, or cannot be staged safely."""


def _regular_file(path: Path, label: str) -> os.stat_result:
    try:
        info = path.lstat()
    except OSError as exc:
        raise BackupError(f"{label} is missing or unreadable.") from exc
    if not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode) or info.st_nlink != 1:
        raise BackupError(f"{label} must be a single-link regular file, not a link or special file.")
    if info.st_mode & 0o077:
        raise BackupError(f"{label} permissions are too broad; require owner-only access.")
    return info


def _open_regular(path: Path, label: str):
    """Open a private regular file without following a final-component symlink."""
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as exc:
        raise BackupError(f"{label} could not be opened safely.") from exc
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o077:
            raise BackupError(f"{label} changed or is not a private single-link regular file.")
        return os.fdopen(descriptor, "rb")
    except Exception:
        os.close(descriptor)
        raise


@contextmanager
def _safe_tar(path: Path):
    stream = _open_regular(path, "Nextcloud archive")
    try:
        with tarfile.open(fileobj=stream, mode="r:gz") as archive:
            yield archive
    finally:
        stream.close()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with _open_regular(path, path.name) as stream:
        for chunk in iter(lambda: stream.read(CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_private(source: Path, destination: Path, label: str) -> None:
    with _open_regular(source, label) as input_stream:
        descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                             getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            with os.fdopen(descriptor, "wb") as output:
                shutil.copyfileobj(input_stream, output, CHUNK_BYTES)
                output.flush()
                os.fsync(output.fileno())
        except Exception:
            destination.unlink(missing_ok=True)
            raise


def verify_backup(backup_dir: Path, max_age_hours: float = 26.0) -> dict[str, object]:
    if not math.isfinite(max_age_hours) or max_age_hours <= 0:
        raise BackupError("Maximum backup age must be a positive finite number.")
    try:
        root_info = backup_dir.lstat()
    except OSError as exc:
        raise BackupError("Backup directory is missing or unreadable.") from exc
    if not stat.S_ISDIR(root_info.st_mode) or stat.S_ISLNK(root_info.st_mode):
        raise BackupError("Backup path must be a real directory, not a symbolic link.")
    if root_info.st_mode & 0o077:
        raise BackupError("Backup directory permissions are too broad; require owner-only access.")
    if hasattr(os, "geteuid") and root_info.st_uid != os.geteuid():
        raise BackupError("Backup directory must be owned by the current operator.")
    root = backup_dir.resolve(strict=True)

    manifest = root / "SHA256SUMS"
    manifest_info = _regular_file(manifest, "Checksum manifest")
    if manifest_info.st_size <= 0 or manifest_info.st_size > MAX_MANIFEST_BYTES:
        raise BackupError("Checksum manifest is empty or exceeds its size limit.")
    age_hours = (time.time() - manifest_info.st_mtime) / 3600
    if age_hours < 0 or age_hours > max_age_hours:
        raise BackupError(f"Backup manifest is outside the allowed age window ({age_hours:.1f} hours).")

    entries: dict[str, str] = {}
    try:
        with _open_regular(manifest, "Checksum manifest") as stream:
            lines = stream.read(MAX_MANIFEST_BYTES + 1).decode("ascii").splitlines()
    except (OSError, UnicodeError) as exc:
        raise BackupError("Checksum manifest cannot be decoded safely.") from exc
    for line in lines:
        digest, separator, name = line.partition("  ")
        if not separator or len(digest) != 64 or any(ch not in "0123456789abcdefABCDEF" for ch in digest):
            raise BackupError("Checksum manifest contains a malformed entry.")
        if name not in REQUIRED_FILES | OPTIONAL_FILES or name in entries:
            raise BackupError("Checksum manifest contains an unexpected or duplicate file.")
        entries[name] = digest.lower()
    if not REQUIRED_FILES.issubset(entries) or not set(entries).issubset(REQUIRED_FILES | OPTIONAL_FILES):
        raise BackupError("Checksum manifest must cover both required backup components and only approved optional files.")

    expected_directory_entries = {"SHA256SUMS", *METADATA_FILES, *entries}
    try:
        with os.scandir(root) as directory:
            actual_directory_entries = {entry.name for entry in directory}
    except OSError as exc:
        raise BackupError("Backup directory entries cannot be inspected safely.") from exc
    if actual_directory_entries != expected_directory_entries:
        raise BackupError("Backup directory contains unmanifested or missing entries.")
    for metadata_name in METADATA_FILES:
        metadata_info = _regular_file(root / metadata_name, metadata_name)
        if metadata_info.st_size <= 0 or metadata_info.st_size > 16 * 1024:
            raise BackupError("Backup README metadata is empty or exceeds its size limit.")

    verified: dict[str, Path] = {}
    for name, expected in entries.items():
        path = root / name
        info = _regular_file(path, name)
        if info.st_size <= 0 and name != "control-api-audit.jsonl":
            raise BackupError(f"{name} is empty.")
        limit = (MAX_SQL_BYTES if name == "database.sql" else
                 16 * 1024 * 1024 if name == "control-api-audit.jsonl" else MAX_ARCHIVE_BYTES)
        if info.st_size > limit:
            raise BackupError(f"{name} exceeds its configured size limit.")
        if _sha256(path) != expected:
            raise BackupError(f"{name} checksum does not match.")
        verified[name] = path

    return {
        "backup_dir": root,
        "database": verified["database.sql"],
        "archive": verified["nextcloud-files.tar.gz"],
        "audit": verified.get("control-api-audit.jsonl"),
        "manifest_age_hours": round(age_hours, 2),
        "database_bytes": verified["database.sql"].stat().st_size,
        "archive_bytes": verified["nextcloud-files.tar.gz"].stat().st_size,
    }


def inspect_archive(archive: Path) -> tuple[list[tarfile.TarInfo], int, int]:
    members: list[tarfile.TarInfo] = []
    seen: set[str] = set()
    roots: set[str] = set()
    total_bytes = 0
    try:
        with _safe_tar(archive) as tar:
            for member in tar:
                if len(members) >= MAX_MEMBERS:
                    raise BackupError("Nextcloud archive contains too many entries.")
                raw_name = member.name
                if not raw_name or "\\" in raw_name:
                    raise BackupError("Nextcloud archive contains an invalid path.")
                raw_parts = raw_name.rstrip("/").split("/")
                if any(part in ("", ".", "..") or ":" in part or
                       any(ord(char) < 32 or ord(char) == 127 for char in part)
                       for part in raw_parts):
                    raise BackupError("Nextcloud archive contains an invalid or traversing path component.")
                path = PurePosixPath(raw_name)
                if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
                    raise BackupError("Nextcloud archive contains an absolute or traversing path.")
                normalized = path.as_posix().rstrip("/")
                if not normalized or normalized in seen:
                    raise BackupError("Nextcloud archive contains an empty or duplicate path.")
                seen.add(normalized)
                parts = path.parts
                if parts[0] not in EXPECTED_ROOTS:
                    raise BackupError("Nextcloud archive contains a path outside approved data roots.")
                if member.mode & 0o7000:
                    raise BackupError("Nextcloud archive contains setuid, setgid or sticky permissions.")
                if member.isdir():
                    if len(parts) == 1:
                        roots.add(parts[0])
                elif member.isreg() and getattr(member, "sparse", None) is None:
                    if member.size < 0 or member.size > MAX_MEMBER_BYTES:
                        raise BackupError("Nextcloud archive contains an oversized file.")
                    total_bytes += member.size
                    if total_bytes > MAX_UNPACKED_BYTES:
                        raise BackupError("Nextcloud archive exceeds the total extraction limit.")
                else:
                    raise BackupError("Nextcloud archive contains a link or special filesystem entry.")
                members.append(member)
    except BackupError:
        raise
    except (OSError, EOFError, tarfile.TarError, zlib.error) as exc:
        raise BackupError("Nextcloud archive is damaged or cannot be read.") from exc
    if roots != EXPECTED_ROOTS:
        raise BackupError("Nextcloud archive is missing one or more required data directories.")
    return members, total_bytes, len(members)


def _safe_target(target: Path) -> tuple[Path, Path]:
    if not target.is_absolute() or target.exists() or target.is_symlink():
        raise BackupError("Staging target must be an absolute path that does not already exist.")
    parent = target.parent
    try:
        info = parent.lstat()
    except OSError as exc:
        raise BackupError("Staging parent directory must already exist.") from exc
    if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
        raise BackupError("Staging parent must be a real directory.")
    if parent.absolute() != parent.resolve(strict=True):
        raise BackupError("Staging parent path must not contain symbolic-link components.")
    if hasattr(os, "geteuid") and info.st_uid != os.geteuid():
        raise BackupError("Staging parent must be owned by the current operator.")
    if info.st_mode & 0o077:
        raise BackupError("Staging parent must be owner-only; group/world access is not permitted.")
    return parent.resolve(strict=True), target


def _extract_archive(archive: Path, members: list[tarfile.TarInfo], files_root: Path) -> None:
    directories = {files_root}
    for member in members:
        if member.isdir():
            directories.add(files_root.joinpath(*PurePosixPath(member.name).parts))
        else:
            directories.add(files_root.joinpath(*PurePosixPath(member.name).parts[:-1]))
    for directory in sorted(directories, key=lambda p: len(p.parts)):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)

    with _safe_tar(archive) as tar:
        for member in members:
            if member.isdir():
                continue
            relative = PurePosixPath(member.name)
            destination = files_root.joinpath(*relative.parts)
            parent = destination.parent
            if destination.exists() or destination.is_symlink() or not parent.is_dir() or parent.is_symlink():
                raise BackupError("Extraction encountered an unexpected filesystem object.")
            source = tar.extractfile(member)
            if source is None:
                raise BackupError("Archive file contents could not be read.")
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(destination, flags, 0o600)
            copied = 0
            try:
                with os.fdopen(descriptor, "wb") as output, source:
                    while copied < member.size:
                        chunk = source.read(min(CHUNK_BYTES, member.size - copied))
                        if not chunk:
                            raise BackupError("Archive file ended before its declared size.")
                        output.write(chunk)
                        copied += len(chunk)
                    output.flush()
                    os.fsync(output.fileno())
            except Exception:
                destination.unlink(missing_ok=True)
                raise


def stage_restore(backup_dir: Path, target: Path, max_age_hours: float = 26.0) -> dict[str, object]:
    backup = verify_backup(backup_dir, max_age_hours=max_age_hours)
    members, unpacked_bytes, member_count = inspect_archive(backup["archive"])
    parent, destination = _safe_target(target)
    if destination.parent.resolve(strict=True) != parent:
        raise BackupError("Staging target parent changed during validation.")

    os.mkdir(destination, 0o700)
    try:
        _copy_private(backup["database"], destination / "database.sql", "Database dump")
        if backup["audit"] is not None:
            _copy_private(backup["audit"], destination / "control-api-audit.jsonl", "Control API audit file")
        files_root = destination / "nextcloud-files"
        files_root.mkdir(mode=0o700)
        _extract_archive(backup["archive"], members, files_root)
        report = {
            "result": "STAGED_FOR_ISOLATED_REHEARSAL",
            "database_bytes": backup["database_bytes"],
            "archive_bytes": backup["archive_bytes"],
            "audit_included": backup["audit"] is not None,
            "extracted_bytes": unpacked_bytes,
            "archive_entries": member_count,
            "manifest_age_hours": backup["manifest_age_hours"],
            "production_restore_performed": False,
            "sql_import_performed": False,
        }
        (destination / "RESTORE-REHEARSAL.txt").write_text(
            "RF983 CLOUD isolated restore rehearsal staging\n"
            "The database dump and Nextcloud files were checksum-verified and safely staged.\n"
            "No SQL import, Docker command, production write or in-place restore was performed.\n"
            "Continue only in a separate, empty test instance using the matching Nextcloud version.\n",
            encoding="utf-8",
        )
        os.chmod(destination / "RESTORE-REHEARSAL.txt", 0o600)
        return report
    except Exception:
        shutil.rmtree(destination, ignore_errors=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup_dir", type=Path)
    parser.add_argument("staging_dir", type=Path, nargs="?")
    parser.add_argument("--max-age-hours", type=float, default=26.0)
    parser.add_argument("--verify-only", action="store_true",
                        help="Verify checksums and archive safety without creating a staging directory.")
    args = parser.parse_args()
    try:
        if args.verify_only:
            if args.staging_dir is not None:
                raise BackupError("Do not supply a staging directory with --verify-only.")
            verified = verify_backup(args.backup_dir, args.max_age_hours)
            _, unpacked, count = inspect_archive(verified["archive"])
            report = {
                "result": "VERIFIED_NOT_RESTORED",
                "database_bytes": verified["database_bytes"],
                "archive_bytes": verified["archive_bytes"],
                "archive_entries": count,
                "extracted_bytes": unpacked,
                "manifest_age_hours": verified["manifest_age_hours"],
                "production_restore_performed": False,
            }
        else:
            if args.staging_dir is None:
                raise BackupError("A new absolute staging directory is required unless --verify-only is used.")
            report = stage_restore(args.backup_dir, args.staging_dir, args.max_age_hours)
    except (BackupError, OSError, EOFError, tarfile.TarError, zlib.error) as exc:
        print(f"BLOCKED: {exc}")
        return 2
    if report["result"] == "VERIFIED_NOT_RESTORED":
        print("PASS: backup checksums and archive safety verified; no files were restored.")
    else:
        print("PASS: backup verified and safely staged; isolated application restore is still required.")
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
