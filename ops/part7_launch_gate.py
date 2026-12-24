#!/usr/bin/env python3
"""Evidence-based, fail-closed Part 7 launch gate.

The manifest is operator-supplied evidence. This tool verifies its structure,
freshness, file digests and independent sign-off identities; it does not run
production tests, approve news, or claim that evidence is genuine.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from evidence_bundle_seal import read_artifact_bytes

REQUIRED_CHECKS = {
    "ci": timedelta(hours=24),
    "part5_approval": timedelta(minutes=30),
    "part7_preflight": timedelta(minutes=30),
    "editorial_signoff": timedelta(hours=2),
    "audio_signoff": timedelta(hours=2),
    "scheduler_rehearsal": timedelta(minutes=30),
    "independent_stream_probe": timedelta(minutes=15),
    "backup_restore": timedelta(hours=24),
    "monitoring_alert_test": timedelta(minutes=15),
}


def parse_time(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field}: timezone-aware ISO-8601 timestamp required")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field}: invalid ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{field}: timezone offset required")
    return parsed.astimezone(timezone.utc)


def digest_file(evidence_root, relative_path):
    return hashlib.sha256(read_artifact_bytes(str(evidence_root), relative_path)).hexdigest()


def evaluate_manifest(manifest, evidence_root, *, at=None):
    now = parse_time(at, "at") if at else datetime.now(timezone.utc)
    root = str(evidence_root)
    blockers = []
    checks = manifest.get("checks") if isinstance(manifest, dict) else None
    if not isinstance(checks, list):
        return {
            "decision": "NO-GO",
            "evaluated_at": now.isoformat(),
            "blockers": ["checks_must_be_a_list"],
            "checks": [],
            "limitations": ["This tool verifies supplied evidence metadata and digests only."],
        }

    by_id = {}
    for index, check in enumerate(checks):
        if not isinstance(check, dict):
            blockers.append(f"checks[{index}]:not_an_object")
            continue
        check_id = check.get("check_id")
        if not isinstance(check_id, str) or not check_id.strip():
            blockers.append(f"checks[{index}]:missing_check_id")
            continue
        check_id = check_id.strip()
        if check_id in by_id:
            blockers.append(f"{check_id}:duplicate_check")
            continue
        by_id[check_id] = check

    unexpected_ids = set(by_id) - set(REQUIRED_CHECKS)
    blockers.extend(f"{check_id}:unexpected_check_id" for check_id in sorted(unexpected_ids))

    results = []
    for check_id, max_age in REQUIRED_CHECKS.items():
        check = by_id.get(check_id)
        item_blockers = []
        if check is None:
            item_blockers.append("required_evidence_missing")
            observed = None
        else:
            if check.get("status") != "PASS":
                item_blockers.append("status_not_PASS")
            try:
                observed = parse_time(check.get("observed_at"), f"{check_id}.observed_at")
                age = now - observed
                if age < timedelta(0):
                    item_blockers.append("evidence_timestamp_in_future")
                elif age > max_age:
                    item_blockers.append("evidence_expired")
            except ValueError as exc:
                observed = None
                item_blockers.append(str(exc))

            relative = check.get("evidence_file")
            expected_digest = check.get("sha256")
            if not isinstance(relative, str) or not relative.strip():
                item_blockers.append("evidence_file_missing")
            elif not isinstance(expected_digest, str) or len(expected_digest) != 64 or any(
                c not in "0123456789abcdef" for c in expected_digest
            ):
                item_blockers.append("sha256_invalid")
            else:
                if (
                    relative.startswith("/")
                    or "\\" in relative
                    or any(part in ("", ".", "..") for part in relative.split("/"))
                ):
                    item_blockers.append("evidence_path_outside_root")
                else:
                    try:
                        actual_digest = digest_file(root, relative)
                    except FileNotFoundError:
                        item_blockers.append("evidence_file_not_found")
                    except (OSError, ValueError):
                        item_blockers.append("evidence_file_unsafe_or_unreadable")
                    else:
                        if actual_digest != expected_digest:
                            item_blockers.append("evidence_digest_mismatch")

            verifier = check.get("verified_by")
            role = check.get("verifier_role")
            if not isinstance(verifier, str) or not verifier.strip():
                item_blockers.append("verifier_identity_missing")
            if not isinstance(role, str) or not role.strip():
                item_blockers.append("verifier_role_missing")

        results.append({
            "check_id": check_id,
            "observed_at": observed.isoformat() if observed else None,
            "blockers": item_blockers,
        })
        blockers.extend(f"{check_id}:{reason}" for reason in item_blockers)

    # Editorial and audio approvals must be attributable to different people.
    editorial = by_id.get("editorial_signoff", {})
    audio = by_id.get("audio_signoff", {})
    editor_name = editorial.get("verified_by") if isinstance(editorial, dict) else None
    audio_name = audio.get("verified_by") if isinstance(audio, dict) else None
    if isinstance(editor_name, str) and isinstance(audio_name, str) and editor_name.strip().casefold() == audio_name.strip().casefold():
        blockers.append("editorial_and_audio_reviewers_must_be_independent")

    # Require an explicit independent listener-side verifier, not the broadcast
    # operator or the person who prepared the audio.
    stream = by_id.get("independent_stream_probe", {})
    stream_role = stream.get("verifier_role") if isinstance(stream, dict) else None
    if stream_role != "independent_listener":
        blockers.append("independent_stream_probe_requires_independent_listener_role")

    return {
        "schema_version": 1,
        "decision": "GO" if not blockers else "NO-GO",
        "evaluated_at": now.isoformat(),
        "required_checks": len(REQUIRED_CHECKS),
        "passed_checks": sum(not result["blockers"] for result in results),
        "blockers": sorted(set(blockers)),
        "checks": results,
        "limitations": [
            "This tool verifies supplied evidence metadata, freshness and SHA-256 digests only.",
            "It does not independently authenticate the verifier, execute CI or probe the public stream.",
            "A GO is an evidence completeness result, not editorial approval or broadcast authorization.",
            "A human launch authority must review original evidence and make the final decision.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, help="Operator evidence manifest JSON")
    parser.add_argument("--evidence-root", required=True, help="Directory containing referenced evidence files")
    parser.add_argument("--at", help="Optional timezone-aware evaluation time for controlled tests")
    args = parser.parse_args()
    try:
        manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
        report = evaluate_manifest(manifest, args.evidence_root, at=args.at)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(json.dumps({"decision": "NO-GO", "error": str(exc)}, indent=2), file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["decision"] == "GO" else 2


if __name__ == "__main__":
    raise SystemExit(main())
