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
from unittest.mock import patch

from media_backup import restore_media_backup, verify_media_backup
from restore_bundle import restore_bundle


def _artifact_fingerprint(path: Path) -> dict:
    """Identify one regular backup artifact through a no-follow file descriptor."""
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if nofollow is None:
        raise OSError("race-resistant no-follow backup opening is unavailable")
    flags = os.O_RDONLY | nofollow | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(path, flags)
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("backup artifact must be a regular file, not a symlink or special file")
        digest = hashlib.sha256()
        size = 0
        while True:
            chunk = os.read(descriptor, 1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
        after = os.fstat(descriptor)
        before_state = (
            before.st_dev, before.st_ino, before.st_size,
            before.st_mtime_ns, before.st_ctime_ns,
        )
        after_state = (
            after.st_dev, after.st_ino, after.st_size,
            after.st_mtime_ns, after.st_ctime_ns,
        )
        if before_state != after_state or size != before.st_size:
            raise ValueError("backup artifact changed while its identity was being calculated")
        return {"bytes": size, "sha256": digest.hexdigest()}
    finally:
        os.close(descriptor)


def _write_json_report(report: dict, destination: Path) -> Path:
    """Publish a private JSON report atomically without overwriting prior evidence."""
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"recovery report already exists: {destination.name}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".rf983-recovery-report-", suffix=".tmp", dir=destination.parent
    )
    temporary = Path(temporary_name)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        # A hard link publishes the complete file and refuses to overwrite evidence.
        os.link(temporary, destination)
        if os.name == "posix":
            directory_fd = os.open(
                destination.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
            )
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
    finally:
        temporary.unlink(missing_ok=True)
    return destination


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


def _verify_rollback_integrity(bundle: Path, work: Path) -> tuple[bool, str]:
    """Inject a second-file replacement failure and verify the first rolls back."""
    directory = work / "rollback-safety"
    directory.mkdir(mode=0o700)
    state_target = directory / "restored-state.json"
    database_target = directory / "restored-automation.sqlite3"
    state_target.write_text('{"preserve": "original-state"}', encoding="utf-8")
    with sqlite3.connect(database_target) as connection:
        connection.execute("CREATE TABLE preserved(value TEXT)")
        connection.execute("INSERT INTO preserved VALUES('original-database')")
    original_state = state_target.read_bytes()
    original_database = database_target.read_bytes()

    real_replace = os.replace
    replace_calls = 0
    injected_failure_seen = False

    def fail_second_replace(source, destination):
        nonlocal replace_calls
        replace_calls += 1
        if replace_calls == 2:
            raise OSError("RF983 recovery-drill injected replacement failure")
        return real_replace(source, destination)

    try:
        with patch("restore_bundle.os.replace", side_effect=fail_second_replace):
            try:
                restore_bundle(bundle, state_target, database_target)
            except OSError as exc:
                injected_failure_seen = (
                    str(exc) == "RF983 recovery-drill injected replacement failure"
                )
            except Exception:
                injected_failure_seen = False
    except Exception:
        return False, "rollback fault-injection rehearsal could not complete"

    originals_preserved = (
        state_target.is_file()
        and database_target.is_file()
        and state_target.read_bytes() == original_state
        and database_target.read_bytes() == original_database
    )
    temporary_files = list(directory.glob(".*.rf983-stage-*")) + list(
        directory.glob(".*.rf983-rollback-*")
    )
    clean = not temporary_files
    ok = injected_failure_seen and replace_calls >= 3 and originals_preserved and clean
    if ok:
        return True, "injected second-file failure restored the first target; original state and database remained byte-identical and temporary files were cleaned"
    return False, "rollback fault-injection did not preserve both original files and clean temporary files"

def run_recovery_drill(bundle: Path, media_bundle: Path | None = None) -> dict:
    """Restore backup artifacts beneath private temporary storage only."""
    checks: list[dict] = []
    artifact_paths = [("state_database_zip", Path(bundle))]
    if media_bundle is not None:
        artifact_paths.append(("media_tar", Path(media_bundle)))
    artifact_before: dict[str, dict | None] = {}
    artifact_records: list[dict] = []
    for kind, path in artifact_paths:
        try:
            fingerprint = _artifact_fingerprint(path)
            artifact_before[kind] = fingerprint
            artifact_records.append({"kind": kind, "name": path.name, **fingerprint})
        except (OSError, ValueError):
            artifact_before[kind] = None
            artifact_records.append({"kind": kind, "name": path.name, "available": False})

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    with tempfile.TemporaryDirectory(prefix="rf983-recovery-drill-") as work_name:
        work = Path(work_name)
        state_target = work / "restored-state.json"
        database_target = work / "restored-automation.sqlite3"
        base_restored = False
        if artifact_before["state_database_zip"] is None:
            add("isolated_restore", False,
                "state/database backup is missing or is not a regular file; no production target was used")
        else:
            try:
                restore_bundle(Path(bundle), state_target, database_target)
                base_restored = state_target.is_file() and database_target.is_file()
                add("isolated_restore", base_restored,
                    "state and database restored into temporary storage")
            except (OSError, ValueError, KeyError, json.JSONDecodeError,
                    zipfile.BadZipFile, sqlite3.Error, RuntimeError):
                add("isolated_restore", False,
                    "state/database verification or isolated restore failed; no production target was used")

        if base_restored:
            try:
                state = json.loads(state_target.read_text(encoding="utf-8"))
                state_ok = isinstance(state, dict)
                add("restored_state_json", state_ok,
                    "restored state is a valid JSON object" if state_ok
                    else "restored state is not a JSON object")
            except (OSError, ValueError, json.JSONDecodeError):
                add("restored_state_json", False, "restored state could not be read as a JSON object")

            try:
                db = sqlite3.connect(
                    f"file:{database_target.resolve()}?mode=ro", uri=True, timeout=10
                )
                try:
                    result = db.execute("PRAGMA quick_check").fetchone()
                    db_ok = bool(result and result[0] == "ok")
                finally:
                    db.close()
                add("restored_sqlite_integrity", db_ok,
                    "restored database passed SQLite quick_check" if db_ok
                    else "restored database failed SQLite quick_check")
            except sqlite3.Error:
                add("restored_sqlite_integrity", False,
                    "restored database could not complete SQLite quick_check")

            if os.name == "posix":
                try:
                    state_mode = stat.S_IMODE(state_target.stat().st_mode)
                    database_mode = stat.S_IMODE(database_target.stat().st_mode)
                    private = (state_mode & 0o077) == 0 and (database_mode & 0o077) == 0
                    add("restored_file_permissions", private,
                        "restored files are owner-only" if private
                        else "restored files have group or world permissions")
                except OSError:
                    add("restored_file_permissions", False,
                        "restored file permissions could not be inspected")
            else:
                add("restored_file_permissions", True,
                    "POSIX permission check is not applicable on this platform")

        if base_restored:
            rollback_ok, rollback_detail = _verify_rollback_integrity(Path(bundle), work)
            add("restore_rollback_integrity", rollback_ok, rollback_detail)

        if media_bundle is not None:
            if artifact_before["media_tar"] is None:
                add("isolated_media_restore", False,
                    "media backup is missing or is not a regular file; no production target was used")
            else:
                try:
                    media_target = work / "restored-media"
                    manifest = verify_media_backup(Path(media_bundle))
                    restore_media_backup(Path(media_bundle), media_target)
                    media_ok, detail = _verify_restored_media(media_target, manifest)
                    add("isolated_media_restore", media_ok, detail)
                except (OSError, ValueError, KeyError, tarfile.TarError):
                    add("isolated_media_restore", False,
                        "media verification or isolated restore failed; no production target was used")

    source_unchanged = True
    for kind, path in artifact_paths:
        before = artifact_before[kind]
        try:
            after = _artifact_fingerprint(path)
        except (OSError, ValueError):
            after = None
        if before is None or after != before:
            source_unchanged = False
    add(
        "source_artifacts_unchanged",
        source_unchanged,
        "source backup artifacts remained byte-identical throughout the drill"
        if source_unchanged else
        "a source backup artifact was unavailable or changed during the drill",
    )

    failures = sum(not item["ok"] for item in checks)
    scope = (
        "isolated_state_database_media_restore"
        if media_bundle is not None else "isolated_temporary_restore"
    )
    return {
        "schema_version": 2 if media_bundle is not None else 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "ok": failures == 0,
        "scope": scope,
        "checks": checks,
        "artifacts": artifact_records,
        "summary": {"passed": len(checks) - failures, "failed": failures},
    }

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", help="path to the RF983 state/database backup ZIP")
    parser.add_argument("--media-bundle", help="optional RF983 media backup TAR to restore and verify too")
    parser.add_argument("--json", action="store_true", help="print a JSON report")
    parser.add_argument(
        "--output", help="write a private JSON evidence report; the destination must not exist"
    )
    args = parser.parse_args()

    report = run_recovery_drill(Path(args.bundle), Path(args.media_bundle) if args.media_bundle else None)
    if args.output:
        try:
            report_path = _write_json_report(report, Path(args.output))
            print(f"Recovery evidence report saved: {report_path}")
        except (OSError, ValueError) as exc:
            print(f"Recovery evidence report could not be saved: {exc}")
            return 1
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
