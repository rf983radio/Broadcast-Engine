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
import os
import stat
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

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


def _open_directory_path(path: Path) -> int:
    """Open an absolute directory without following any symlink component."""
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("evidence_path_outside_root")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_DIRECTORY", 0)
    )
    descriptor = os.open(path.anchor, flags)
    try:
        for component in path.parts[1:]:
            next_descriptor = os.open(component, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = next_descriptor
        if not stat.S_ISDIR(os.fstat(descriptor).st_mode):
            raise ValueError("evidence root is not a directory")
        return descriptor
    except Exception:
        os.close(descriptor)
        raise


def digest_file(root: Path, relative: str) -> str:
    """Hash a root-relative regular file using no-follow directory descriptors."""
    if (not isinstance(relative, str) or not relative or relative.startswith("/")
            or "\\\\" in relative):
        raise ValueError("evidence_path_outside_root")
    parts = relative.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError("evidence_path_outside_root")

    directory_flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_DIRECTORY", 0)
    )
    file_flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    root_fd = _open_directory_path(Path(root))
    opened = []
    try:
        current_fd = root_fd
        for component in parts[:-1]:
            next_fd = os.open(component, directory_flags, dir_fd=current_fd)
            opened.append(next_fd)
            current_fd = next_fd
        file_fd = os.open(parts[-1], file_flags, dir_fd=current_fd)
        opened.append(file_fd)
        before = os.fstat(file_fd)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("evidence target is not a regular file")
        digest = hashlib.sha256()
        total = 0
        while True:
            chunk = os.read(file_fd, 1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > 50 * 1024 * 1024:
                raise ValueError("evidence file exceeds the 50 MiB safety limit")
            digest.update(chunk)
        after = os.fstat(file_fd)
        signature_before = (
            before.st_dev, before.st_ino, before.st_size,
            before.st_mtime_ns, before.st_ctime_ns,
        )
        signature_after = (
            after.st_dev, after.st_ino, after.st_size,
            after.st_mtime_ns, after.st_ctime_ns,
        )
        if signature_before != signature_after or total != before.st_size:
            raise OSError("evidence file changed while being read")
        return digest.hexdigest()
    finally:
        for descriptor in reversed(opened):
            os.close(descriptor)
        os.close(root_fd)


def evaluate_manifest(manifest, evidence_root, *, at=None):
    now = parse_time(at, "at") if at else datetime.now(timezone.utc)
    root = Path(evidence_root).resolve()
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
                try:
                    actual_digest = digest_file(root, relative)
                except ValueError as exc:
                    if str(exc) == "evidence_path_outside_root":
                        item_blockers.append("evidence_path_outside_root")
                    else:
                        item_blockers.append("evidence_file_not_found")
                except OSError:
                    item_blockers.append("evidence_file_not_found")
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
