#!/usr/bin/env python3
"""Verify integrity and release-schema consistency of a private RF983 evidence bundle."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path

EXPECTED = {
    "host", "monitor", "soak", "listeners", "media", "rights",
    "audio", "content_governance", "part5", "decision",
}
EXPECTED_STEPS = {
    "host_acceptance", "broadcast_rights_clearance", "rights_evidence_file_integrity",
    "content_governance_clearance", "monitor", "soak", "listeners", "media", "audio",
    "part5_content_evidence_clearance",
}
REQUIRED_GO_CHECKS = {
    "host_acceptance",
    "independent_monitor",
    "continuous_stream_soak",
    "concurrent_listener_smoke",
    "media_decode_audit",
    "broadcast_rights_clearance",
    "public_audio_decode",
    "content_governance_clearance",
    "part5_content_evidence_clearance",
}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_MANIFEST_BYTES = 1_000_000
MAX_REPORT_BYTES = 16 * 1024 * 1024


class EvidenceError(ValueError):
    """The evidence bundle is malformed or cannot be verified."""


def _open_evidence_directory(path: Path) -> int:
    """Pin the evidence directory using descriptor-relative, no-follow traversal."""
    if not path.is_absolute() or ".." in path.parts:
        raise EvidenceError("evidence directory must be an absolute normalized path")
    directory_flag = getattr(os, "O_DIRECTORY", 0)
    nofollow_flag = getattr(os, "O_NOFOLLOW", 0)
    if (
        not directory_flag
        or not nofollow_flag
        or os.open not in getattr(os, "supports_dir_fd", set())
    ):
        raise EvidenceError("race-resistant evidence directory opening is unavailable")

    flags = os.O_RDONLY | directory_flag | nofollow_flag
    try:
        descriptor = os.open("/", flags)
        for component in path.parts[1:]:
            next_descriptor = os.open(component, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = next_descriptor
        info = os.fstat(descriptor)
        if not stat.S_ISDIR(info.st_mode):
            raise EvidenceError("evidence path must resolve to a real directory")
        if os.name == "posix":
            if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
                raise EvidenceError("evidence directory must be owned by the verifier and owner-only")
        return descriptor
    except EvidenceError:
        if "descriptor" in locals():
            os.close(descriptor)
        raise
    except OSError as exc:
        if "descriptor" in locals():
            os.close(descriptor)
        raise EvidenceError("cannot safely open evidence directory") from exc


def _read_regular_bytes_at(
    directory_fd: int, name: str, *, maximum: int, label: str,
) -> bytes:
    """Read one private regular file relative to a pinned directory descriptor."""
    if not name or name in {".", ".."} or "/" in name or "\\\\" in name:
        raise EvidenceError(f"invalid {label} filename")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        descriptor = os.open(name, flags, dir_fd=directory_fd)
    except OSError as exc:
        raise EvidenceError(f"cannot safely open {label}: {name}") from exc
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise EvidenceError(f"{label} is not a regular file: {name}")
        if before.st_size > maximum:
            raise EvidenceError(f"{label} exceeds the safe size limit: {name}")
        if os.name == "posix":
            if before.st_uid != os.geteuid() or stat.S_IMODE(before.st_mode) & 0o077:
                raise EvidenceError(f"{label} must be owned by the verifier and owner-only: {name}")
            if before.st_nlink != 1:
                raise EvidenceError(f"{label} must not be hard-linked: {name}")

        chunks = []
        remaining = maximum + 1
        while remaining:
            chunk = os.read(descriptor, min(1024 * 1024, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
        after = os.fstat(descriptor)
        before_state = (
            before.st_dev, before.st_ino, before.st_size,
            before.st_mtime_ns, before.st_ctime_ns,
        )
        after_state = (
            after.st_dev, after.st_ino, after.st_size,
            after.st_mtime_ns, after.st_ctime_ns,
        )
        if before_state != after_state or len(raw) != before.st_size:
            raise EvidenceError(f"{label} changed while it was being read: {name}")
        if len(raw) > maximum:
            raise EvidenceError(f"{label} exceeds the safe size limit: {name}")
        return raw
    except OSError as exc:
        raise EvidenceError(f"cannot read {label}: {name}") from exc
    finally:
        os.close(descriptor)


def _path_still_matches_directory(path: Path, directory_fd: int) -> bool:
    """Detect replacement of the selected path while the bundle was verified."""
    try:
        path_info = os.stat(path, follow_symlinks=False)
        descriptor_info = os.fstat(directory_fd)
    except OSError:
        return False
    return (
        stat.S_ISDIR(path_info.st_mode)
        and path_info.st_dev == descriptor_info.st_dev
        and path_info.st_ino == descriptor_info.st_ino
    )


def _decode_object(raw: bytes, name: str) -> dict:
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise EvidenceError(f"cannot read valid JSON: {name}") from exc
    if not isinstance(value, dict):
        raise EvidenceError(f"expected a JSON object: {name}")
    return value


def verify_bundle(directory: Path) -> dict:
    """Verify the exact release bundle using pinned, owner-only evidence files."""
    directory = Path(directory).absolute()
    directory_fd = _open_evidence_directory(directory)
    try:
        manifest_raw = _read_regular_bytes_at(
            directory_fd, "integrity-manifest.json",
            maximum=MAX_MANIFEST_BYTES, label="integrity manifest",
        )
        manifest = _decode_object(manifest_raw, "integrity-manifest.json")
        schema = manifest.get("schema_version")
        if isinstance(schema, bool) or not isinstance(schema, int) or schema != 1:
            raise EvidenceError("unsupported integrity manifest schema")
        artifacts = manifest.get("artifacts")
        if not isinstance(artifacts, list) or len(artifacts) != len(EXPECTED):
            raise EvidenceError(
                "manifest must describe exactly ten artifacts "
                "(nine evidence reports plus the decision report)"
            )

        names = []
        for item in artifacts:
            if not isinstance(item, dict):
                raise EvidenceError("manifest artifact entry must be an object")
            name = item.get("name")
            if not isinstance(name, str) or name not in EXPECTED:
                raise EvidenceError("manifest contains an unexpected artifact name")
            names.append(name)
            size = item.get("bytes")
            digest = item.get("sha256")
            if isinstance(size, bool) or not isinstance(size, int) or size < 0:
                raise EvidenceError(f"invalid byte length for {name}")
            if not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
                raise EvidenceError(f"invalid SHA-256 digest for {name}")
        if set(names) != EXPECTED or len(names) != len(set(names)):
            raise EvidenceError("manifest has missing or duplicate artifact names")

        verified = []
        reports = {}
        for item in artifacts:
            name = item["name"]
            filename = f"{name}.json"
            raw = _read_regular_bytes_at(
                directory_fd, filename,
                maximum=MAX_REPORT_BYTES, label="evidence report",
            )
            if len(raw) != item["bytes"] or hashlib.sha256(raw).hexdigest() != item["sha256"]:
                raise EvidenceError(f"integrity mismatch: {name}")
            reports[name] = _decode_object(raw, filename)
            verified.append(name)

        decision = reports["decision"]
        decision_name = decision.get("decision", "INVALID")
        if manifest.get("decision") != decision_name:
            raise EvidenceError("manifest decision does not match decision report")
        gate_code = manifest.get("gate_exit_code")
        if (
            isinstance(gate_code, bool)
            or not isinstance(gate_code, int)
            or not 0 <= gate_code <= 255
        ):
            raise EvidenceError("manifest gate exit code is invalid")

        steps = manifest.get("steps")
        if not isinstance(steps, list) or len(steps) != len(EXPECTED_STEPS):
            raise EvidenceError("manifest must contain nine producer exit statuses")
        step_names = []
        step_codes = {}
        for step in steps:
            if not isinstance(step, dict) or not isinstance(step.get("name"), str):
                raise EvidenceError("invalid producer status entry")
            code = step.get("exit_code")
            if (
                isinstance(code, bool)
                or not isinstance(code, int)
                or not 0 <= code <= 255
            ):
                raise EvidenceError("invalid producer exit code")
            step_names.append(step["name"])
            step_codes[step["name"]] = code
        if set(step_names) != EXPECTED_STEPS or len(step_names) != len(set(step_names)):
            raise EvidenceError("manifest producer statuses are incomplete or duplicated")

        if not isinstance(decision_name, str) or decision_name not in {"GO", "NO_GO"}:
            raise EvidenceError("decision report must use the GO or NO_GO decision")
        checks = decision.get("checks")
        decision_schema = decision.get("schema_version")
        if (
            isinstance(decision_schema, bool)
            or not isinstance(decision_schema, int)
            or decision_schema != 3
            or decision.get("ok") is not (decision_name == "GO")
            or not isinstance(checks, list)
            or len(checks) != len(REQUIRED_GO_CHECKS)
            or any(
                not isinstance(check, dict)
                or not isinstance(check.get("name"), str)
                or not isinstance(check.get("ok"), bool)
                for check in checks
            )
            or {check["name"] for check in checks} != REQUIRED_GO_CHECKS
            or len({check["name"] for check in checks}) != len(checks)
        ):
            raise EvidenceError(
                "decision report must use schema 3, a consistent decision flag, "
                "and exactly nine uniquely named boolean release checks; "
                "a GO decision requires nine passing release checks"
            )

        all_checks_pass = all(check["ok"] is True for check in checks)
        if decision_name == "GO":
            if (
                gate_code != 0
                or not all_checks_pass
                or any(code != 0 for code in step_codes.values())
            ):
                raise EvidenceError(
                    "GO decision must contain exactly nine passing release checks, "
                    "a zero gate exit code, and nine successful producer exit statuses"
                )
        elif gate_code == 0 or all_checks_pass:
            raise EvidenceError(
                "NO_GO decision must contain a failed release check and a non-zero gate exit code"
            )

        if not _path_still_matches_directory(directory, directory_fd):
            raise EvidenceError("evidence directory path changed during verification")

        return {
            "ok": True,
            "decision": decision_name,
            "gate_exit_code": gate_code,
            "verified_files": sorted(verified),
            "note": (
                "Hashes verify file integrity against this manifest, not authenticity "
                "or live service health."
            ),
        }
    finally:
        os.close(directory_fd)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence_directory", type=Path)
    args = parser.parse_args()
    try:
        result = verify_bundle(args.evidence_directory)
    except EvidenceError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
