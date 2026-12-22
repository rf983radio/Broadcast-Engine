#!/usr/bin/env python3
"""Verify the integrity and freshness of an RF983 operational acceptance bundle.

Offline and read-only: never contacts the stream, mutates evidence, or controls
services. A valid bundle is point-in-time evidence, not launch authorisation.
"""
from __future__ import annotations
import argparse, hashlib, json, os, stat
from datetime import datetime, timezone
from pathlib import Path

ARTIFACT_FILES = {
    "readiness": "readiness.json",
    "runtime_rights_acceptance": "runtime-rights-acceptance.json",
    "backup_freshness": "backup-freshness.json",
    "state_recovery_drill": "state-recovery-drill.json",
    "media_recovery_drill": "media-recovery-drill.json",
    "audit_integrity": "audit-integrity.json",
    "incident_sources": "incident-sources.json",
    "public_stream_acceptance": "public-stream-acceptance.json",
}
REQUIRED_CHECKS = {
    "host_runtime_readiness", "runtime_broadcast_rights", "backup_freshness",
    "state_backup_recovery", "media_backup_recovery", "operator_audit_integrity",
    "incident_source_availability", "public_stream_release_gate",
}

def _reject_symlinks(path: Path, label: str) -> None:
    if not path.is_absolute():
        raise ValueError(label + "_must_be_absolute")
    for part in (path, *path.parents):
        try:
            if part.is_symlink():
                raise ValueError(label + "_must_not_contain_symlinks")
        except OSError as exc:
            raise ValueError(label + "_path_unverifiable") from exc

def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_json_key")
        result[key] = value
    return result

def _read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid_or_unreadable_json:" + path.name) from exc
    if not isinstance(value, dict):
        raise ValueError("json_root_must_be_object:" + path.name)
    return value

def _private_file(path: Path, label: str) -> None:
    if not path.is_file():
        raise ValueError(label + "_must_be_regular_file")
    if os.name == "posix" and stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError(label + "_must_be_owner_only")

def verify_bundle(report_path: str | Path, *, now: datetime | None = None,
                  max_age_seconds: int = 86400) -> dict:
    report_file = Path(report_path)
    _reject_symlinks(report_file, "report_path")
    if report_file.name != "acceptance-report.json":
        raise ValueError("report_filename_must_be_acceptance-report.json")
    _private_file(report_file, "acceptance_report")
    root = report_file.parent
    _reject_symlinks(root, "evidence_directory")
    if not root.is_dir():
        raise ValueError("evidence_directory_missing")
    if os.name == "posix" and stat.S_IMODE(root.stat().st_mode) & 0o077:
        raise ValueError("evidence_directory_must_be_owner_only")
    if isinstance(max_age_seconds, bool) or not isinstance(max_age_seconds, int) or not 1 <= max_age_seconds <= 604800:
        raise ValueError("max_age_seconds_out_of_range")
    report = _read_json(report_file)
    if report.get("schema_version") != 1:
        raise ValueError("unsupported_acceptance_schema")
    if report.get("decision") != "GO" or report.get("ok") is not True:
        raise ValueError("acceptance_decision_is_not_go")
    if Path(str(report.get("evidence_directory", ""))).resolve() != root.resolve():
        raise ValueError("evidence_directory_binding_mismatch")
    try:
        generated = datetime.fromisoformat(str(report["generated_at"]).replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("invalid_acceptance_timestamp") from exc
    if generated.tzinfo is None or generated.utcoffset() is None:
        raise ValueError("acceptance_timestamp_must_be_timezone_aware")
    generated = generated.astimezone(timezone.utc)
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("verification_time_must_be_timezone_aware")
    age = (current.astimezone(timezone.utc) - generated).total_seconds()
    if age < -60:
        raise ValueError("acceptance_timestamp_is_in_the_future")
    if age > max_age_seconds:
        raise ValueError("acceptance_evidence_is_stale")
    checks = report.get("checks")
    if not isinstance(checks, list) or len(checks) != len(REQUIRED_CHECKS):
        raise ValueError("acceptance_check_set_incomplete")
    names = [item.get("name") for item in checks if isinstance(item, dict)]
    if len(names) != len(checks) or len(set(names)) != len(names) or set(names) != REQUIRED_CHECKS:
        raise ValueError("acceptance_check_set_invalid")
    if any(item.get("ok") is not True for item in checks):
        raise ValueError("acceptance_contains_failed_check")
    if report.get("summary") != {"passed": 8, "failed": 0, "total": 8}:
        raise ValueError("acceptance_summary_mismatch")
    artifacts = report.get("artifacts")
    if not isinstance(artifacts, list) or len(artifacts) != len(ARTIFACT_FILES):
        raise ValueError("artifact_manifest_incomplete")
    seen, verified = set(), []
    for item in artifacts:
        if not isinstance(item, dict):
            raise ValueError("artifact_manifest_entry_invalid")
        name = item.get("name")
        if name not in ARTIFACT_FILES or name in seen:
            raise ValueError("artifact_manifest_name_invalid")
        seen.add(name)
        path = root / ARTIFACT_FILES[name]
        _reject_symlinks(path, "artifact_path")
        _private_file(path, "acceptance_artifact")
        digest, size = hashlib.sha256(), 0
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
                size += len(chunk)
        if item.get("bytes") != size or item.get("sha256") != digest.hexdigest():
            raise ValueError("artifact_integrity_mismatch:" + name)
        verified.append(name)
    if seen != set(ARTIFACT_FILES):
        raise ValueError("artifact_manifest_name_set_incomplete")
    return {
        "ok": True, "decision": "EVIDENCE_BUNDLE_VALID",
        "generated_at": generated.isoformat(), "age_seconds": int(max(0, age)),
        "checks_verified": len(checks), "artifacts_verified": len(verified),
        "broadcast_authorized": False,
        "limitations": [
            "This verifies local evidence integrity and freshness only.",
            "It does not create operator approval or authorise a broadcast.",
            "It does not prove evidence provenance against a privileged host administrator.",
            "A separate whole-project release decision remains mandatory.",
        ],
    }

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", help="Path to acceptance-report.json")
    parser.add_argument("--max-age-seconds", type=int, default=86400)
    args = parser.parse_args()
    try:
        result = verify_bundle(args.report, max_age_seconds=args.max_age_seconds)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"ok": False, "decision": "EVIDENCE_BUNDLE_INVALID",
                          "reason": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
