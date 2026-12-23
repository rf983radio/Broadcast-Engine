#!/usr/bin/env python3
"""Verify the integrity and internal consistency of a local acceptance evidence bundle."""
from __future__ import annotations
import argparse, hashlib, json, math, os, re, stat, sys
from datetime import datetime
from pathlib import Path

ARTIFACT_FILES = {
    "readiness": "readiness.json",
    "backup_freshness": "backup-freshness.json",
    "state_recovery_drill": "state-recovery-drill.json",
    "media_recovery_drill": "media-recovery-drill.json",
    "audit_integrity": "audit-integrity.json",
    "incident_sources": "incident-sources.json",
    "runtime_rights_acceptance": "runtime-rights-acceptance.json",
    "host_clock_sync": "host-clock-sync.json",
    "public_audio_watchdog": "public-audio-watchdog.json",
    "public_stream_acceptance": "public-stream-acceptance.json",
}
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_MAX_REPORT_BYTES = 16 * 1024 * 1024
_MAX_ARTIFACT_BYTES = 64 * 1024 * 1024

def _private_regular_file(path: Path, *, maximum_bytes: int) -> tuple[int, os.stat_result]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError("evidence item is not a regular file")
        if stat.S_IMODE(metadata.st_mode) & 0o077:
            raise PermissionError("evidence files must be owner-only (mode 0600)")
        if metadata.st_size > maximum_bytes:
            raise ValueError("evidence item exceeds the permitted size limit")
        return descriptor, metadata
    except Exception:
        os.close(descriptor)
        raise

def _read_json(path: Path, *, maximum_bytes: int) -> dict:
    descriptor, metadata = _private_regular_file(path, maximum_bytes=maximum_bytes)
    try:
        chunks, remaining = [], maximum_bytes + 1
        while remaining:
            chunk = os.read(descriptor, min(1024 * 1024, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
        if len(raw) > maximum_bytes or len(raw) != metadata.st_size:
            raise ValueError("evidence file changed or exceeded its size limit while reading")
    finally:
        os.close(descriptor)
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("evidence item is not valid UTF-8 JSON") from exc
    if not isinstance(value, dict):
        raise ValueError("evidence JSON root must be an object")
    return value

def _hash_file(path: Path) -> tuple[int, str]:
    descriptor, metadata = _private_regular_file(path, maximum_bytes=_MAX_ARTIFACT_BYTES)
    digest, size = hashlib.sha256(), 0
    try:
        while True:
            chunk = os.read(descriptor, 1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            digest.update(chunk)
        after = os.fstat(descriptor)
        before_state = (metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns)
        after_state = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
        if before_state != after_state or size != metadata.st_size:
            raise ValueError("evidence artifact changed while being verified")
    finally:
        os.close(descriptor)
    return size, digest.hexdigest()

def _aware_timestamp(value: object) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() is not None

def _reject_symlink_components(path: Path, label: str) -> None:
    """Reject relative paths and symlinks in every existing path component."""
    if not path.is_absolute():
        raise ValueError(label + " path must be absolute")
    for component in (path, *path.parents):
        try:
            if component.is_symlink():
                raise ValueError(label + " path must not contain symbolic links")
        except OSError as exc:
            raise ValueError(label + " path components could not be inspected") from exc


def verify_operational_acceptance(evidence_dir: Path) -> dict:
    """Verify a bundle using fixed filenames; never follow manifest-supplied paths."""
    root = Path(evidence_dir)
    _reject_symlink_components(root, "evidence directory")
    if not root.is_dir():
        raise ValueError("evidence directory must be an existing directory")
    if stat.S_IMODE(root.stat().st_mode) & 0o077:
        raise PermissionError("evidence directory must be owner-only (mode 0700)")
    report = _read_json(root / "acceptance-report.json", maximum_bytes=_MAX_REPORT_BYTES)
    if isinstance(report.get("schema_version"), bool) or report.get("schema_version") != 1:
        raise ValueError("unsupported acceptance report schema")
    if not _aware_timestamp(report.get("generated_at")):
        raise ValueError("acceptance report timestamp must be timezone-aware")
    decision, ok = report.get("decision"), report.get("ok")
    if not isinstance(decision, str) or decision not in {"GO", "NO_GO"} or not isinstance(ok, bool):
        raise ValueError("acceptance decision fields are invalid")
    checks = report.get("checks")
    if not isinstance(checks, list) or not checks:
        raise ValueError("acceptance checks must be a non-empty list")
    names = []
    for item in checks:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"]:
            raise ValueError("acceptance check entry is malformed")
        if not isinstance(item.get("ok"), bool):
            raise ValueError("acceptance check result must be boolean")
        names.append(item["name"])
    if len(set(names)) != len(names):
        raise ValueError("acceptance check names must be unique")
    required_checks = {
        "host_runtime_readiness", "runtime_broadcast_rights", "backup_freshness",
        "state_backup_recovery", "media_backup_recovery", "operator_audit_integrity",
        "incident_source_availability", "host_clock_synchronization",
        "public_audio_watchdog_health", "public_stream_release_gate",
    }
    if set(names) != required_checks:
        raise ValueError("acceptance check set is incomplete or unsupported")
    failed = sum(item["ok"] is False for item in checks)
    summary = report.get("summary")
    expected = {"passed": len(checks) - failed, "failed": failed, "total": len(checks)}
    if (not isinstance(summary, dict) or any(isinstance(summary.get(key), bool) or not isinstance(summary.get(key), int) for key in expected) or summary != expected):
        raise ValueError("acceptance summary does not match its check results")
    if (decision == "GO") != (failed == 0) or ok != (failed == 0):
        raise ValueError("acceptance decision conflicts with its check results")
    manifest = report.get("artifacts")
    if not isinstance(manifest, list) or len(manifest) != len(ARTIFACT_FILES):
        raise ValueError("acceptance artifact manifest is incomplete")
    entries = {}
    for item in manifest:
        if not isinstance(item, dict):
            raise ValueError("artifact manifest entry is malformed")
        name, size, digest = item.get("name"), item.get("bytes"), item.get("sha256")
        if not isinstance(name, str) or name not in ARTIFACT_FILES or name in entries:
            raise ValueError("artifact manifest contains an unknown or duplicate item")
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise ValueError("artifact manifest size is invalid")
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            raise ValueError("artifact manifest digest is invalid")
        entries[name] = (size, digest)
    if set(entries) != set(ARTIFACT_FILES):
        raise ValueError("artifact manifest does not contain the required evidence set")
    clock_sync = _read_json(root / ARTIFACT_FILES["host_clock_sync"], maximum_bytes=_MAX_REPORT_BYTES)
    if (isinstance(clock_sync.get("schema_version"), bool)
            or clock_sync.get("schema_version") != 1
            or not isinstance(clock_sync.get("ok"), bool)):
        raise ValueError("host clock synchronization evidence schema is invalid")
    clock_checks = clock_sync.get("checks")
    if not isinstance(clock_checks, list) or not clock_checks or any(
        not isinstance(item, dict) or not isinstance(item.get("ok"), bool)
        for item in clock_checks
    ):
        raise ValueError("host clock synchronization evidence checks are invalid")
    clock_check = next(item for item in checks if item["name"] == "host_clock_synchronization")
    if clock_sync["ok"] is not all(item["ok"] for item in clock_checks):
        raise ValueError("host clock synchronization evidence is internally inconsistent")
    if clock_check["ok"] is not clock_sync["ok"]:
        raise ValueError("host clock synchronization check conflicts with its evidence artifact")

    watchdog = _read_json(root / ARTIFACT_FILES["public_audio_watchdog"], maximum_bytes=_MAX_REPORT_BYTES)
    age = watchdog.get("age_seconds")
    decoded_seconds = watchdog.get("decoded_seconds")
    completed_checks = watchdog.get("completed_checks")
    if (
        not isinstance(watchdog.get("available"), bool)
        or not isinstance(watchdog.get("stale"), bool)
        or not isinstance(watchdog.get("state"), str)
        or watchdog.get("service") != "rf983-stream-watchdog"
        or not isinstance(watchdog.get("probe_ok"), bool)
        or not isinstance(watchdog.get("audio_decoded"), bool)
        or not isinstance(watchdog.get("silence_checked"), bool)
        or (age is not None and (
            isinstance(age, bool) or not isinstance(age, (int, float))
            or not math.isfinite(age) or age < 0
        ))
        or isinstance(decoded_seconds, bool) or not isinstance(decoded_seconds, (int, float))
        or not math.isfinite(decoded_seconds)
        or decoded_seconds < 0
        or isinstance(completed_checks, bool) or not isinstance(completed_checks, int)
        or completed_checks < 0
    ):
        raise ValueError("public audio watchdog evidence schema is invalid")
    watchdog_ok = (
        watchdog["available"] is True and watchdog["stale"] is False
        and watchdog["service"] == "rf983-stream-watchdog"
        and watchdog["state"] == "healthy" and watchdog["probe_ok"] is True
        and watchdog["audio_decoded"] is True and watchdog["silence_checked"] is True and completed_checks >= 1
        and age is not None and age <= 3600 and decoded_seconds > 0
    )
    watchdog_check = next(item for item in checks if item["name"] == "public_audio_watchdog_health")
    if watchdog_check["ok"] is not watchdog_ok:
        raise ValueError("public audio watchdog check conflicts with its evidence artifact")

    runtime_rights = _read_json(root / ARTIFACT_FILES["runtime_rights_acceptance"], maximum_bytes=_MAX_REPORT_BYTES)
    if runtime_rights.get("schema_version") != 1 or not isinstance(runtime_rights.get("ok"), bool):
        raise ValueError("runtime rights acceptance evidence schema is invalid")
    if decision == "GO" and runtime_rights.get("ok") is not True:
        raise ValueError("GO decision conflicts with runtime rights acceptance evidence")
    runtime_check = next(item for item in checks if item["name"] == "runtime_broadcast_rights")
    if runtime_check["ok"] is not runtime_rights["ok"]:
        raise ValueError("runtime rights check conflicts with its evidence artifact")
    verified = []
    for name, filename in ARTIFACT_FILES.items():
        size, digest = _hash_file(root / filename)
        if (size, digest) != entries[name]:
            raise ValueError("artifact integrity check failed: " + name)
        verified.append({"name": name, "bytes": size, "sha256": digest, "ok": True})
    return {
        "schema_version": 1, "verified": True, "decision": decision,
        "checks": {"passed": len(checks) - failed, "failed": failed, "total": len(checks)},
        "artifacts": verified,
        "scope": ("verifies local artifact hashes and report consistency only; it does not prove "
                  "who created the evidence, that the host is trustworthy, or that live services "
                  "remain healthy after evidence collection"),
    }

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence_directory", type=Path,
                        help="private timestamped directory containing acceptance-report.json")
    args = parser.parse_args()
    try:
        result = verify_operational_acceptance(args.evidence_directory)
    except (OSError, ValueError, PermissionError) as exc:
        print(json.dumps({"verified": False, "error": type(exc).__name__,
                          "detail": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
