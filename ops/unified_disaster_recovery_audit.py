#!/usr/bin/env python3
"""Read-only unified inventory and recoverability audit for RF983 state and media backups."""
from __future__ import annotations
import argparse, json, os, re, stat, sys, tarfile, tempfile, zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from media_backup import verify_media_backup
from restore_bundle import verify_bundle

STATE_PATTERN = re.compile(r"^rf983-backup-\d{8}T\d{12}Z\.zip$")
MEDIA_PATTERN = re.compile(r"^rf983-media-\d{8}T\d{12}Z\.tar$")
FUTURE_SKEW = timedelta(seconds=30)

def _utc(now):
    value = now or datetime.now(timezone.utc)
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("audit clock must be timezone-aware")
    return value.astimezone(timezone.utc)

def _integer(name, value, minimum):
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")

def _age(name, value):
    import math
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)) or not 0.1 <= float(value) <= 720:
        raise ValueError(f"{name} must be a finite number between 0.1 and 720 hours")

def _manifest_time(value):
    if not isinstance(value, str) or not value:
        raise ValueError("backup manifest creation timestamp is missing")
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError("backup manifest creation timestamp is invalid") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("backup manifest creation timestamp has no timezone")
    return parsed.astimezone(timezone.utc)

def _verify_state(path):
    with tempfile.TemporaryDirectory(prefix="rf983-state-audit-") as work:
        verify_bundle(path, Path(work))
        with zipfile.ZipFile(path) as archive:
            manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
    return _manifest_time(manifest.get("created_at"))

def _verify_media(path):
    return _manifest_time(verify_media_backup(path).get("created_at"))

def _audit_class(directory, *, kind, pattern, verifier, now, maximum_age_hours, minimum_archives, target_retention):
    if directory.is_symlink() or not directory.exists() or not directory.is_dir():
        return {"kind": kind, "ready": False, "directory_available": False,
                "summary": {"discovered": 0, "valid": 0, "invalid": 0, "fresh": 0},
                "archives": [], "checks": [{"name": kind + "_directory", "ok": False,
                "detail": "backup directory is missing, unavailable or a symbolic link"}]}
    archives = []
    try:
        with os.scandir(directory) as entries:
            prefix, suffix = (("rf983-backup-", ".zip") if kind == "state"
                              else ("rf983-media-", ".tar"))
            candidates = sorted((entry.name, Path(entry.path), entry.is_symlink(),
                                 bool(pattern.fullmatch(entry.name)))
                                for entry in entries
                                if entry.name.startswith(prefix) and entry.name.endswith(suffix))
    except OSError:
        return {"kind": kind, "ready": False, "directory_available": False,
                "summary": {"discovered": 0, "valid": 0, "invalid": 0, "fresh": 0},
                "archives": [], "checks": [{"name": kind + "_directory", "ok": False,
                "detail": "backup directory could not be inspected"}]}
    for filename, path, is_link, valid_name in candidates:
        item = {"name": filename, "valid": False, "fresh": False}
        try:
            if not valid_name:
                raise ValueError("archive filename does not match the RF983 timestamp format")
            if is_link:
                raise ValueError("symbolic link archive is not allowed")
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("archive is not a regular file")
            if stat.S_IMODE(info.st_mode) & 0o077:
                raise PermissionError("archive permissions are not owner-only")
            created = verifier(path)
            age = now - created
            if age < -FUTURE_SKEW:
                raise ValueError("backup manifest timestamp is materially in the future")
            seconds = max(0, int(age.total_seconds()))
            item.update({"valid": True, "fresh": seconds <= maximum_age_hours * 3600,
                         "bytes": info.st_size, "created_at": created.isoformat(),
                         "age_seconds": seconds, "integrity": "verified"})
        except (OSError, ValueError, KeyError, TypeError, UnicodeError,
                zipfile.BadZipFile, zipfile.LargeZipFile, tarfile.TarError) as exc:
            item["error"] = type(exc).__name__
        archives.append(item)
    valid = sum(item["valid"] for item in archives)
    invalid = len(archives) - valid
    fresh = sum(item["fresh"] for item in archives)
    checks = [
        {"name": kind + "_minimum_valid_archives", "ok": valid >= minimum_archives,
         "detail": f"{valid} verified archive(s); minimum required: {minimum_archives}"},
        {"name": kind + "_fresh_backup_available", "ok": fresh > 0,
         "detail": f"{fresh} verified archive(s) within {maximum_age_hours:g} hours"},
        {"name": kind + "_retention_target", "ok": valid >= target_retention,
         "warning": valid < target_retention,
         "detail": f"{valid} verified archive(s); target retention: {target_retention}"},
        {"name": kind + "_archive_integrity", "ok": invalid == 0,
         "detail": f"{invalid} invalid archive(s) out of {len(archives)} discovered"},
    ]
    failed = sum(not c["ok"] and not c.get("warning") for c in checks)
    return {"kind": kind, "ready": failed == 0, "directory_available": True,
            "summary": {"discovered": len(archives), "valid": valid, "invalid": invalid, "fresh": fresh},
            "policy": {"maximum_age_hours": maximum_age_hours, "minimum_archives": minimum_archives,
                       "target_retention": target_retention},
            "archives": archives, "checks": checks}

def audit_disaster_recovery(state_directory, media_directory, *, state_max_age_hours=36,
        media_max_age_hours=192, state_minimum_archives=1, media_minimum_archives=1,
        state_target_retention=14, media_target_retention=4, data_directory=None,
        media_root=None, require_separate_filesystems=False, now=None):
    current = _utc(now)
    _age("state_max_age_hours", state_max_age_hours)
    _age("media_max_age_hours", media_max_age_hours)
    _integer("state_minimum_archives", state_minimum_archives, 0)
    _integer("media_minimum_archives", media_minimum_archives, 0)
    _integer("state_target_retention", state_target_retention, 1)
    _integer("media_target_retention", media_target_retention, 1)
    if state_target_retention < state_minimum_archives or media_target_retention < media_minimum_archives:
        raise ValueError("retention targets cannot be lower than minimum archive requirements")
    state = _audit_class(Path(state_directory), kind="state", pattern=STATE_PATTERN,
        verifier=_verify_state, now=current, maximum_age_hours=state_max_age_hours,
        minimum_archives=state_minimum_archives, target_retention=state_target_retention)
    media = _audit_class(Path(media_directory), kind="media", pattern=MEDIA_PATTERN,
        verifier=_verify_media, now=current, maximum_age_hours=media_max_age_hours,
        minimum_archives=media_minimum_archives, target_retention=media_target_retention)
    separation = []
    for role, source, backup in (("state", data_directory, Path(state_directory)),
                                 ("media", media_root, Path(media_directory))):
        if source is None:
            continue
        try:
            if source.is_symlink() or backup.is_symlink():
                raise OSError("symbolic link in storage path")
            si, bi = source.stat(), backup.stat()
            if not stat.S_ISDIR(si.st_mode) or not stat.S_ISDIR(bi.st_mode):
                raise OSError("storage path is not a directory")
            same = si.st_dev == bi.st_dev
            separation.append({"name": role + "_backup_filesystem_separation",
                "ok": not same or not require_separate_filesystems, "warning": same and not require_separate_filesystems,
                "detail": "source and backup share a filesystem; a device failure can affect both"
                if same else "source and backup are on different filesystems"})
        except OSError:
            separation.append({"name": role + "_backup_filesystem_separation", "ok": False,
                               "detail": "source/backup filesystem separation could not be verified"})
    checks = state["checks"] + media["checks"] + separation
    failed = sum(not c["ok"] and not c.get("warning") for c in checks)
    warnings = sum(bool(c.get("warning")) for c in checks)
    return {"schema_version": 1, "checked_at": current.isoformat(),
        "ready": failed == 0, "decision": "GO" if failed == 0 else "NO_GO",
        "summary": {"failed_checks": failed, "warnings": warnings,
                    "state_archives": state["summary"], "media_archives": media["summary"]},
        "state": state, "media": media, "filesystem_separation": separation,
        "scope": "read-only verification of every recognized local state ZIP and media TAR archive, freshness, retention and optional filesystem separation; it does not create or delete backups, perform a live restore, prove off-host copies, or certify recovery from host loss"}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-directory", default=os.environ.get("RF983_BACKUP_DIR", "/var/backups/rf983"))
    parser.add_argument("--media-directory", default=os.environ.get("RF983_MEDIA_BACKUP_DIR", "/var/backups/rf983/media"))
    parser.add_argument("--data-directory", default="/var/lib/rf983")
    parser.add_argument("--media-root", default=os.environ.get("RF983_MEDIA_ROOT", "/var/lib/rf983/media"))
    parser.add_argument("--state-max-age-hours", type=float, default=36)
    parser.add_argument("--media-max-age-hours", type=float, default=192)
    parser.add_argument("--state-minimum-archives", type=int, default=1)
    parser.add_argument("--media-minimum-archives", type=int, default=1)
    parser.add_argument("--state-target-retention", type=int, default=14)
    parser.add_argument("--media-target-retention", type=int, default=4)
    parser.add_argument("--require-separate-filesystems", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        report = audit_disaster_recovery(Path(args.state_directory), Path(args.media_directory),
            state_max_age_hours=args.state_max_age_hours, media_max_age_hours=args.media_max_age_hours,
            state_minimum_archives=args.state_minimum_archives, media_minimum_archives=args.media_minimum_archives,
            state_target_retention=args.state_target_retention, media_target_retention=args.media_target_retention,
            data_directory=Path(args.data_directory), media_root=Path(args.media_root),
            require_separate_filesystems=args.require_separate_filesystems)
    except (OSError, ValueError) as exc:
        print(json.dumps({"ready": False, "decision": "NO_GO", "error": type(exc).__name__,
                          "detail": str(exc)}), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for section in (report["state"], report["media"]):
            for check in section["checks"]:
                status = "WARN" if check.get("warning") else ("PASS" if check["ok"] else "FAIL")
                print(f"[{status}] {check['name']}: {check['detail']}")
            for archive in section["archives"]:
                if not archive["valid"]:
                    print(f"[FAIL] {section['kind']} archive {archive['name']}: {archive['error']}")
        for check in report["filesystem_separation"]:
            status = "WARN" if check.get("warning") else ("PASS" if check["ok"] else "FAIL")
            print(f"[{status}] {check['name']}: {check['detail']}")
        print(f"Decision: {report['decision']} ({report['summary']['failed_checks']} failed, {report['summary']['warnings']} warning(s))")
        print(report["scope"])
    return 0 if report["ready"] else 1

if __name__ == "__main__":
    raise SystemExit(main())
