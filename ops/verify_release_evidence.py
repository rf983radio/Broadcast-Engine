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
    "host_acceptance", "broadcast_rights_clearance", "content_governance_clearance",
    "monitor", "soak", "listeners", "media", "audio", "part5_content_evidence_clearance",
}
REQUIRED_GO_CHECKS = {
    "host_acceptance",
    "independent_monitor",
    "continuous_stream_soak",
    "concurrent_listener_smoke",
    "media_decode_audit",
    "broadcast_rights_clearance",
    "public_audio_decode",
    "content_governance_clearance", "part5_content_evidence_clearance",
}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_MANIFEST_BYTES = 1_000_000
MAX_REPORT_BYTES = 16 * 1024 * 1024


class EvidenceError(ValueError):
    """The evidence bundle is malformed or cannot be verified."""


def _reject_symlink_components(path: Path, label: str) -> None:
    """Reject symlinks in the selected path and every parent component."""
    for component in (path, *path.parents):
        try:
            if component.is_symlink():
                raise EvidenceError(f"{label} path contains an unsafe symbolic link")
        except OSError as exc:
            raise EvidenceError(f"{label} path could not be inspected") from exc


def _read_regular_bytes(path: Path, *, maximum: int, label: str) -> bytes:
    """Open a regular file without following its final symlink and enforce a size cap."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise EvidenceError(f"cannot safely open {label}: {path.name}") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise EvidenceError(f"{label} is not a regular file: {path.name}")
        if info.st_size > maximum:
            raise EvidenceError(f"{label} exceeds the safe size limit: {path.name}")
        chunks = []
        remaining = maximum + 1
        while remaining:
            chunk = os.read(fd, min(1024 * 1024, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
        if len(raw) > maximum:
            raise EvidenceError(f"{label} exceeds the safe size limit: {path.name}")
        return raw
    except OSError as exc:
        raise EvidenceError(f"cannot read {label}: {path.name}") from exc
    finally:
        os.close(fd)


def _decode_object(raw: bytes, name: str) -> dict:
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise EvidenceError(f"cannot read valid JSON: {name}") from exc
    if not isinstance(value, dict):
        raise EvidenceError(f"expected a JSON object: {name}")
    return value


def _read_object(path: Path, *, maximum: int = MAX_REPORT_BYTES) -> dict:
    return _decode_object(
        _read_regular_bytes(path, maximum=maximum, label="JSON report"),
        path.name,
    )


def verify_bundle(directory: Path) -> dict:
    """Verify all ten runner artifacts and enforce the exact production GO schema."""
    directory = Path(directory).absolute()
    _reject_symlink_components(directory, "evidence directory")
    if not directory.is_dir():
        raise EvidenceError("evidence path must be a real directory, not a symlink")

    manifest_path = directory / "integrity-manifest.json"
    manifest = _read_object(
        manifest_path, maximum=MAX_MANIFEST_BYTES,
    )
    schema = manifest.get("schema_version")
    if isinstance(schema, bool) or schema != 1:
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
        path = directory / f"{name}.json"
        raw = _read_regular_bytes(path, maximum=MAX_REPORT_BYTES, label="evidence report")
        if len(raw) != item["bytes"] or hashlib.sha256(raw).hexdigest() != item["sha256"]:
            raise EvidenceError(f"integrity mismatch: {name}")
        reports[name] = _decode_object(raw, path.name)
        verified.append(name)

    decision = reports["decision"]
    decision_name = decision.get("decision", "INVALID")
    if manifest.get("decision") != decision_name:
        raise EvidenceError("manifest decision does not match decision report")
    gate_code = manifest.get("gate_exit_code")
    if isinstance(gate_code, bool) or not isinstance(gate_code, int):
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
        if isinstance(code, bool) or not isinstance(code, int):
            raise EvidenceError("invalid producer exit code")
        step_names.append(step["name"])
        step_codes[step["name"]] = code
    if set(step_names) != EXPECTED_STEPS or len(step_names) != len(set(step_names)):
        raise EvidenceError("manifest producer statuses are incomplete or duplicated")

    if decision_name == "GO":
        checks = decision.get("checks")
        if (
            gate_code != 0
            or decision.get("ok") is not True
            or decision.get("schema_version") != 3
            or not isinstance(checks, list)
            or len(checks) != len(REQUIRED_GO_CHECKS)
            or any(
                not isinstance(check, dict)
                or not isinstance(check.get("name"), str)
                or check.get("ok") is not True
                for check in checks
            )
            or {check["name"] for check in checks} != REQUIRED_GO_CHECKS
            or len({check["name"] for check in checks}) != len(checks)
            or any(code != 0 for code in step_codes.values())
        ):
            raise EvidenceError(
                "GO decision must contain exactly nine passing release checks, "
                "a zero gate exit code, and nine successful producer exit statuses"
            )
    elif gate_code == 0:
        raise EvidenceError("non-GO decision cannot have a successful gate exit code")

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
