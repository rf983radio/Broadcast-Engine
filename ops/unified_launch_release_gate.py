#!/usr/bin/env python3
"""Combine Part 8 live launch acceptance and Part 7 evidence under an HMAC seal.

This final gate verifies a private HMAC-SHA256 evidence bundle before reading
the exact Part 8 report and Part 7 manifest. It is read-only and never runs
probes, approves news, schedules playback or deploys services.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from evidence_bundle_seal import verify_bundle
from part7_launch_gate import REQUIRED_CHECKS, evaluate_manifest

MAX_REPORT_AGE = timedelta(minutes=30)
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_REVISION = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")

REQUIRED_TOP_LEVEL = {
    "deployed_website",
    "public_website_live_reachability",
    "public_live_api_contract",
    "public_schedule_and_malayalam_news",
    "full_operational_acceptance",
}
REQUIRED_OPERATIONAL_CHECKS = {
    "host_clock_synchronization",
    "host_runtime_readiness",
    "runtime_broadcast_rights",
    "backup_freshness",
    "state_backup_recovery",
    "media_backup_recovery",
    "operator_audit_integrity",
    "incident_source_availability",
    "public_audio_watchdog_health",
    "public_stream_release_gate",
}
REQUIRED_OPERATIONAL_ARTIFACTS = {
    "host_clock_sync",
    "readiness",
    "runtime_rights_acceptance",
    "backup_freshness",
    "state_recovery_drill",
    "media_recovery_drill",
    "audit_integrity",
    "incident_sources",
    "public_audio_watchdog",
    "public_stream_acceptance",
}
SECTION_KEYS = {
    "deployed_website": "website_deployment",
    "public_website_live_reachability": "public_website_live",
    "public_live_api_contract": "public_live_api",
    "public_schedule_and_malayalam_news": "public_content_feeds",
    "full_operational_acceptance": "operational_acceptance",
}


def _time(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field}: timezone-aware timestamp required")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field}: invalid timestamp") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{field}: timezone offset required")
    return parsed.astimezone(timezone.utc)


def _fresh(value, field, now):
    observed = _time(value, field)
    age = now - observed
    if age < timedelta(0):
        raise ValueError(f"{field}: timestamp is in the future")
    if age > MAX_REPORT_AGE:
        raise ValueError(f"{field}: evidence is older than 30 minutes")
    return observed


def _absolute_path_without_symlinks(value, label):
    path = Path(value)
    if not path.is_absolute():
        raise ValueError(f"{label}: absolute path required")
    current = Path(path.anchor)
    for component in path.parts[1:]:
        current = current / component
        try:
            info = current.lstat()
        except OSError as exc:
            raise ValueError(f"{label}: path component is missing or inaccessible") from exc
        if stat.S_ISLNK(info.st_mode):
            raise ValueError(f"{label}: symlink path components are not allowed")
    return path


def _check_set(items, expected_names, label):
    if not isinstance(items, list) or not items:
        raise ValueError(f"{label}: checks must be a non-empty list")
    names = set()
    passed = 0
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"{label}: check {index} is not an object")
        name, ok, detail = item.get("name"), item.get("ok"), item.get("detail")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"{label}: check {index} has no name")
        if name in names:
            raise ValueError(f"{label}: duplicate check {name}")
        names.add(name)
        if not isinstance(ok, bool) or not isinstance(detail, str):
            raise ValueError(f"{label}: malformed check {name}")
        passed += int(ok)
    if expected_names is not None and names != expected_names:
        missing = sorted(expected_names - names)
        unexpected = sorted(names - expected_names)
        raise ValueError(f"{label}: check set mismatch; missing={missing}; unexpected={unexpected}")
    return {"passed": passed, "failed": len(items) - passed, "total": len(items)}, passed == len(items)


def _validate_section(section, label, now, expected_checks=None, require_artifacts=False):
    if not isinstance(section, dict):
        raise ValueError(f"{label}: section is missing or invalid")
    if section.get("skipped") is True:
        raise ValueError(f"{label}: section was skipped")
    _fresh(section.get("checked_at"), label + ".checked_at", now)
    counts, checks_ok = _check_set(section.get("checks"), expected_checks, label)
    summary = section.get("summary")
    if not isinstance(summary, dict) or any(
        isinstance(summary.get(key), bool) or summary.get(key) != value
        for key, value in counts.items()
    ):
        raise ValueError(f"{label}: summary does not match its checks")
    if section.get("ok") is not checks_ok or section.get("decision") != ("GO" if checks_ok else "NO_GO"):
        raise ValueError(f"{label}: decision contradicts its checks")
    if not checks_ok:
        raise ValueError(f"{label}: one or more checks failed")

    if require_artifacts:
        artifacts = section.get("artifacts")
        if not isinstance(artifacts, list):
            raise ValueError(f"{label}: artifact manifest missing")
        names = set()
        for index, artifact in enumerate(artifacts):
            if not isinstance(artifact, dict) or set(artifact) != {"name", "bytes", "sha256"}:
                raise ValueError(f"{label}: malformed artifact {index}")
            name, size, digest = artifact["name"], artifact["bytes"], artifact["sha256"]
            if (not isinstance(name, str) or not name or name in names
                    or isinstance(size, bool) or not isinstance(size, int) or size <= 0
                    or not isinstance(digest, str) or not _SHA256.fullmatch(digest)):
                raise ValueError(f"{label}: invalid artifact {name!r}")
            names.add(name)
        if names != REQUIRED_OPERATIONAL_ARTIFACTS:
            raise ValueError(f"{label}: required operational artifact set is incomplete or unexpected")
    return counts


def _read_sealed_json(path: Path, root: Path, records: dict, label: str):
    path = _absolute_path_without_symlinks(path, label)
    try:
        relative = path.relative_to(root).as_posix()
    except ValueError as exc:
        raise ValueError(f"{label}: file is outside the sealed evidence root") from exc
    record = records.get(relative)
    if not isinstance(record, dict):
        raise ValueError(f"{label}: file is not included in the HMAC-sealed bundle")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        raise ValueError(f"{label}: file is missing or is a symlink") from exc
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size <= 0 or before.st_size > 16 * 1024 * 1024:
            raise ValueError(f"{label}: sealed JSON is not a bounded regular file")
        raw = bytearray()
        while len(raw) <= 16 * 1024 * 1024:
            chunk = os.read(fd, min(65536, 16 * 1024 * 1024 + 1 - len(raw)))
            if not chunk:
                break
            raw.extend(chunk)
        after = os.fstat(fd)
        signature_before = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
        signature_after = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
        if signature_before != signature_after or len(raw) != before.st_size or len(raw) > 16 * 1024 * 1024:
            raise ValueError(f"{label}: file changed while being read")
    finally:
        os.close(fd)
    digest = hashlib.sha256(raw).hexdigest()
    if len(raw) != record.get("bytes") or digest != record.get("sha256"):
        raise ValueError(f"{label}: bytes differ from the verified HMAC-sealed record")
    try:
        return json.loads(raw.decode("utf-8")), relative
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{label}: sealed file is not valid UTF-8 JSON") from exc


def evaluate_unified_release(
    launch_report_path,
    part7_manifest_path,
    evidence_root,
    seal_root,
    seal_key,
    *,
    seal_manifest="evidence-seal.json",
    at=None,
):
    now = _time(at, "at") if at else datetime.now(timezone.utc)
    blockers = []
    launch_summary = None
    part7_result = None
    generated_at = None
    seal_result = None

    try:
        root = _absolute_path_without_symlinks(seal_root, "seal_root")
        key_path = _absolute_path_without_symlinks(seal_key, "seal_key")
        if key_path.is_relative_to(root):
            raise ValueError("HMAC key must be stored outside the sealed evidence root")
        seal_result = verify_bundle(str(root), str(key_path), seal_manifest)
        if seal_result.get("decision") != "VERIFIED" or seal_result.get("ok") is not True:
            raise ValueError("HMAC evidence bundle verification did not return VERIFIED")
        _fresh(seal_result.get("created_at"), "evidence_seal.created_at", now)
        records = {item["path"]: item for item in seal_result.get("artifact_records", [])}
        if not records:
            raise ValueError("HMAC seal did not return verified artifact records")

        launch_report, launch_rel = _read_sealed_json(
            Path(launch_report_path), root, records, "Part 8 launch report"
        )
        part7_manifest, manifest_rel = _read_sealed_json(
            Path(part7_manifest_path), root, records, "Part 7 evidence manifest"
        )
        evidence_root_path = _absolute_path_without_symlinks(evidence_root, "evidence_root")
        if not evidence_root_path.is_dir():
            raise ValueError("evidence_root: directory required")
        evidence_root_path.relative_to(root)

        if not isinstance(part7_manifest, dict) or not isinstance(part7_manifest.get("checks"), list):
            raise ValueError("Part 7 evidence manifest must contain a checks list")
        for index, item in enumerate(part7_manifest["checks"]):
            if not isinstance(item, dict) or not isinstance(item.get("evidence_file"), str):
                raise ValueError(f"Part 7 check {index} has no evidence_file")
            # Inspect the supplied path itself before resolving it. Resolving first
            # would hide a symlink alias and could make an unsealed path appear
            # covered merely because its target is present in the HMAC bundle.
            evidence_file = _absolute_path_without_symlinks(
                evidence_root_path / item["evidence_file"],
                f"Part 7 evidence file {index}",
            )
            evidence_relative_to_root = evidence_file.relative_to(root)
            if ".." in evidence_relative_to_root.parts:
                raise ValueError(f"Part 7 evidence file {index} escapes the sealed root")
            evidence_relative_to_evidence = evidence_file.relative_to(evidence_root_path)
            if ".." in evidence_relative_to_evidence.parts:
                raise ValueError(f"Part 7 evidence file {index} escapes the evidence root")
            relative = evidence_file.relative_to(root).as_posix()
            if relative not in records:
                raise ValueError(f"Part 7 evidence file is not HMAC-sealed: {relative}")

        if not isinstance(launch_report, dict):
            raise ValueError("Part 8 launch report must be an object")
        if launch_report.get("schema_version") != 2:
            raise ValueError("Part 8 launch report schema_version must be 2")
        generated_at = _fresh(launch_report.get("generated_at"), "launch_report.generated_at", now)
        top_counts, top_ok = _check_set(launch_report.get("checks"), REQUIRED_TOP_LEVEL, "launch_report")
        top_summary = launch_report.get("summary")
        if not isinstance(top_summary, dict) or any(
            isinstance(top_summary.get(key), bool) or top_summary.get(key) != value
            for key, value in top_counts.items()
        ):
            raise ValueError("launch_report summary does not match top-level checks")
        if launch_report.get("ok") is not top_ok or launch_report.get("decision") != ("GO" if top_ok else "NO_GO"):
            raise ValueError("launch_report decision contradicts top-level checks")
        if not top_ok:
            raise ValueError("Part 8 launch report contains failed checks")

        for check_name, section_key in SECTION_KEYS.items():
            expected = REQUIRED_OPERATIONAL_CHECKS if check_name == "full_operational_acceptance" else None
            _validate_section(
                launch_report.get(section_key),
                section_key,
                now,
                expected_checks=expected,
                require_artifacts=check_name == "full_operational_acceptance",
            )

        website = launch_report["website_deployment"]
        revision = website.get("source_revision") if isinstance(website, dict) else None
        if not isinstance(revision, str) or not _REVISION.fullmatch(revision):
            raise ValueError("website deployment source revision is missing or malformed")
        launch_summary = top_counts

        supplied_ids = []
        for index, item in enumerate(part7_manifest["checks"]):
            if not isinstance(item, dict) or not isinstance(item.get("check_id"), str):
                raise ValueError(f"Part 7 check {index} has no valid check_id")
            supplied_ids.append(item["check_id"].strip())
        if len(supplied_ids) != len(set(supplied_ids)):
            raise ValueError("Part 7 evidence manifest contains duplicate check IDs")
        unexpected = set(supplied_ids) - set(REQUIRED_CHECKS)
        if unexpected:
            raise ValueError("Part 7 evidence manifest contains unexpected check IDs: " + ", ".join(sorted(unexpected)))
        part7_result = evaluate_manifest(part7_manifest, evidence_root_path, at=now.isoformat())
        if part7_result.get("decision") != "GO" or part7_result.get("blockers"):
            blockers.extend("part7_evidence:" + reason for reason in part7_result.get("blockers", ["decision_not_GO"]))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        blockers.append("sealed_release_bundle:" + str(exc))

    return {
        "schema_version": 1,
        "decision": "GO" if not blockers else "NO-GO",
        "evaluated_at": now.isoformat(),
        "evidence_seal": {
            "verified": bool(seal_result and seal_result.get("decision") == "VERIFIED"),
            "artifact_count": seal_result.get("artifact_count", 0) if seal_result else 0,
            "created_at": seal_result.get("created_at") if seal_result else None,
        },
        "part8_launch_report_generated_at": generated_at.isoformat() if generated_at else None,
        "part8_summary": launch_summary,
        "part7_evidence_summary": {
            "passed": part7_result.get("passed_checks", 0) if part7_result else 0,
            "required": part7_result.get("required_checks", len(REQUIRED_CHECKS)) if part7_result else len(REQUIRED_CHECKS),
        },
        "blockers": sorted(set(blockers)),
        "limitations": [
            "This final gate verifies the HMAC-sealed bundle and supplied report structure; it does not execute live acceptance probes.",
            "HMAC verifies integrity relative to the protected key, not the identity of a human verifier or the truth of a report.",
            "A GO is a cross-part evidence-consistency result, not permission to broadcast or deploy.",
            "The release owner must inspect original evidence and record an explicit human decision.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launch-report", required=True, help="Private JSON report from ops/launch_acceptance.py")
    parser.add_argument("--part7-manifest", required=True, help="Private Part 7 evidence manifest JSON")
    parser.add_argument("--evidence-root", required=True, help="Private directory containing Part 7 evidence files")
    parser.add_argument("--seal-root", required=True, help="Private root of the HMAC-sealed release bundle")
    parser.add_argument("--seal-key", required=True, help="Protected HMAC key stored outside the evidence root")
    parser.add_argument("--seal-manifest", default="evidence-seal.json", help="Relative HMAC seal manifest name")
    parser.add_argument("--at", help="Optional timezone-aware evaluation timestamp for controlled tests")
    args = parser.parse_args()
    report = evaluate_unified_release(
        args.launch_report, args.part7_manifest, args.evidence_root,
        args.seal_root, args.seal_key, seal_manifest=args.seal_manifest, at=args.at,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["decision"] == "GO" else 2


if __name__ == "__main__":
    raise SystemExit(main())
