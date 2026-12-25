#!/usr/bin/env python3
"""Verify RF983 state and media backups have exact copies on a separate mounted filesystem.

This is a read-only audit. A separate mount/device is not proof that the
replica is off-host or independently administered; operators must establish
that property for their own RF983-controlled storage.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sqlite3
import sys
import tarfile
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from media_backup import verify_media_backup
from restore_bundle import verify_bundle

STATE_NAME = re.compile(r"^rf983-backup-\d{8}T\d{12}Z\.zip$")
MEDIA_NAME = re.compile(r"^rf983-media-\d{8}T\d{12}Z\.tar$")
CHUNK_SIZE = 1024 * 1024


def _safe_path(path: Path) -> bool:
    absolute = Path(os.path.abspath(path))
    current = Path(absolute.anchor)
    for part in absolute.parts[1:]:
        current = current / part
        try:
            if current.is_symlink():
                return False
        except OSError:
            return False
    return True


def _latest(directory: Path, pattern: re.Pattern[str]) -> Path | None:
    if not _safe_path(directory) or not directory.is_dir():
        return None
    candidates: list[tuple[int, str, Path]] = []
    with os.scandir(directory) as entries:
        for entry in entries:
            if not pattern.fullmatch(entry.name) or entry.is_symlink():
                continue
            info = entry.stat(follow_symlinks=False)
            if stat.S_ISREG(info.st_mode):
                candidates.append((info.st_mtime_ns, entry.name, Path(entry.path)))
    return max(candidates, default=(0, "", None))[2]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verified_manifest_time(path: Path, role: str) -> datetime:
    """Verify internal archive checksums and return the manifest creation time."""
    if role == "state":
        with tempfile.TemporaryDirectory(prefix="rf983-replica-state-") as work:
            verify_bundle(path, Path(work))
        with zipfile.ZipFile(path) as archive:
            manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
    else:
        manifest = verify_media_backup(path)
    if not isinstance(manifest, dict):
        raise ValueError("backup manifest is not an object")
    value = manifest.get("created_at")
    if not isinstance(value, str) or not value:
        raise ValueError("backup manifest creation timestamp is missing")
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        created = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError("backup manifest creation timestamp is invalid") from exc
    if created.tzinfo is None or created.utcoffset() is None:
        raise ValueError("backup manifest creation timestamp has no timezone")
    return created.astimezone(timezone.utc)


def audit_recovery_replica(
    state_backup_dir: str | Path,
    media_backup_dir: str | Path,
    replica_root: str | Path,
    *,
    max_age_hours: float = 168,
    now: datetime | None = None,
    is_mount_fn: Callable[[str | os.PathLike[str]], bool] = os.path.ismount,
    device_id_fn: Callable[[Path], int] = lambda path: path.stat().st_dev,
) -> dict:
    """Require fresh, byte-identical state and media backups on a distinct mount."""
    if isinstance(max_age_hours, bool) or not isinstance(max_age_hours, (int, float)):
        raise ValueError("max_age_hours must be a positive finite number")
    if not 0 < float(max_age_hours) <= 8760:
        raise ValueError("max_age_hours must be greater than zero and at most 8760")
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    current = current.astimezone(timezone.utc)
    state_dir, media_dir, replica = map(Path, (state_backup_dir, media_backup_dir, replica_root))
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    mount_ok = False
    try:
        mount_ok = _safe_path(replica) and replica.is_dir() and is_mount_fn(replica)
    except OSError:
        mount_ok = False
    add("replica_is_mountpoint", mount_ok,
        "replica root is a mounted directory" if mount_ok
        else "replica root is missing, unsafe, or is not a mountpoint")

    replica_private = False
    try:
        metadata = replica.lstat()
        replica_private = (
            mount_ok and stat.S_ISDIR(metadata.st_mode)
            and (os.name != "posix" or stat.S_IMODE(metadata.st_mode) & 0o077 == 0)
        )
    except OSError:
        replica_private = False
    add("replica_root_private", replica_private,
        "replica root is a private owner-only directory"
        if replica_private else "replica root is not a private owner-only directory")

    device_ok = False
    try:
        if mount_ok and _safe_path(state_dir) and _safe_path(media_dir) and state_dir.is_dir() and media_dir.is_dir():
            replica_device = device_id_fn(replica)
            device_ok = replica_device != device_id_fn(state_dir) and replica_device != device_id_fn(media_dir)
    except OSError:
        device_ok = False
    add("replica_device_separation", device_ok,
        "replica resides on a device distinct from both local backup sources"
        if device_ok else "replica device is shared with a source or source storage is unavailable")

    max_age = timedelta(hours=float(max_age_hours))
    for role, source_dir, pattern in (
        ("state", state_dir, STATE_NAME),
        ("media", media_dir, MEDIA_NAME),
    ):
        source = _latest(source_dir, pattern)
        if source is None:
            add(role + "_source_archive", False, "no safe matching source archive is available")
            add(role + "_replica_match", False, "source archive is unavailable")
            add(role + "_freshness", False, "source archive is unavailable")
            continue
        try:
            source_info = source.lstat()
            if not stat.S_ISREG(source_info.st_mode) or source.is_symlink():
                raise ValueError("source archive is not a regular non-symlink file")
            if os.name == "posix" and stat.S_IMODE(source_info.st_mode) & 0o077:
                raise PermissionError("source archive permissions are not owner-only")
            source_digest = _sha256(source)
            created = _verified_manifest_time(source, role)
            verified_info = source.lstat()
            identity_before = (source_info.st_dev, source_info.st_ino, source_info.st_size,
                               source_info.st_mtime_ns, source_info.st_ctime_ns)
            identity_after = (verified_info.st_dev, verified_info.st_ino, verified_info.st_size,
                              verified_info.st_mtime_ns, verified_info.st_ctime_ns)
            if (not stat.S_ISREG(verified_info.st_mode) or source.is_symlink()
                    or identity_before != identity_after or source_digest != _sha256(source)):
                raise ValueError("source archive changed during integrity verification")
            age = current - created
            fresh = timedelta(seconds=-60) <= age <= max_age
            add(role + "_source_archive", True,
                "source archive is a private regular file with valid internal checksums")
            add(role + "_freshness", fresh,
                "archive manifest timestamp is within the configured freshness window"
                if fresh else "archive manifest timestamp is future-dated or stale")
            target = replica / source.name
            safe_target = _safe_path(target)
            matches = False
            if safe_target:
                target_info = target.lstat()
                target_regular = stat.S_ISREG(target_info.st_mode)
                private = (
                    target_regular and (stat.S_IMODE(target_info.st_mode) & 0o077) == 0
                    if os.name == "posix" else target_regular
                )
                if target_regular:
                    target_digest = _sha256(target)
                    target_after = target.lstat()
                    target_identity_before = (
                        target_info.st_dev, target_info.st_ino, target_info.st_size,
                        target_info.st_mtime_ns, target_info.st_ctime_ns,
                    )
                    target_identity_after = (
                        target_after.st_dev, target_after.st_ino, target_after.st_size,
                        target_after.st_mtime_ns, target_after.st_ctime_ns,
                    )
                    source_digest_after = _sha256(source)
                    source_after = source.lstat()
                    source_identity_after = (
                        source_after.st_dev, source_after.st_ino, source_after.st_size,
                        source_after.st_mtime_ns, source_after.st_ctime_ns,
                    )
                    matches = (
                        stat.S_ISREG(source_after.st_mode) and not source.is_symlink()
                        and identity_before == source_identity_after
                        and target_identity_before == target_identity_after
                        and source_info.st_size == target_info.st_size
                        and source_digest == source_digest_after == target_digest
                        and private
                    )
            add(role + "_replica_match", matches,
                "replica has identical bytes and owner-only permissions"
                if matches else "matching replica is missing, changed, or has unsafe permissions")
        except (OSError, ValueError, KeyError, TypeError, UnicodeError,
                zipfile.BadZipFile, zipfile.LargeZipFile, tarfile.TarError, sqlite3.Error) as exc:
            add(role + "_source_archive", False,
                "source archive failed internal integrity or safety verification (" + type(exc).__name__ + ")")
            add(role + "_freshness", False, "source archive could not be trusted for freshness")
            add(role + "_replica_match", False, "replica is not accepted because its source archive is invalid")

    failed = sum(not item["ok"] for item in checks)
    return {
        "schema_version": 1,
        "generated_at": current.isoformat(),
        "ok": failed == 0,
        "decision": "GO" if failed == 0 else "NO_GO",
        "summary": {"passed": len(checks) - failed, "failed": failed, "total": len(checks)},
        "checks": checks,
        "scope": (
            "read-only internal archive-integrity, manifest-freshness and byte-equality audit for state/media replicas on a "
            "separate mounted device; a separate device or mount does not prove off-host "
            "placement, independent administration, encryption, or recoverability after loss "
            "of the replica host"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-backup-dir", default=os.environ.get("RF983_BACKUP_DIR", "/var/backups/rf983"))
    parser.add_argument("--media-backup-dir", default=os.environ.get("RF983_MEDIA_BACKUP_DIR", "/var/backups/rf983/media"))
    parser.add_argument("--replica-root", default=os.environ.get("RF983_RECOVERY_REPLICA_ROOT", ""))
    parser.add_argument("--max-age-hours", type=float, default=168)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if not args.replica_root:
        print("NO_GO: configure RF983_RECOVERY_REPLICA_ROOT to an RF983-controlled mounted recovery target",
              file=sys.stderr)
        return 2
    try:
        report = audit_recovery_replica(
            args.state_backup_dir, args.media_backup_dir, args.replica_root,
            max_age_hours=args.max_age_hours,
        )
    except (OSError, ValueError) as exc:
        print("NO_GO: recovery replica audit could not run (" + type(exc).__name__ + ")",
              file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for item in report["checks"]:
            print(f"[{'PASS' if item['ok'] else 'FAIL'}] {item['name']}: {item['detail']}")
        print(f"Decision: {report['decision']} ({report['summary']['passed']}/{report['summary']['total']})")
        print(report["scope"])
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
