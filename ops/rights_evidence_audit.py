#!/usr/bin/env python3
"""Verify private, content-addressed evidence files referenced by the rights registry."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_MAX_EVIDENCE_BYTES = 50 * 1024 * 1024


def _open_directory_path(path: Path, *, private: bool = False) -> int:
    """Open an absolute directory by descriptor, refusing symlinks at every level."""
    if not path.is_absolute():
        raise ValueError("directory path must be absolute")
    flags = (os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
             | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_DIRECTORY", 0))
    descriptor = os.open("/", flags)
    try:
        for component in path.parts[1:]:
            next_descriptor = os.open(component, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = next_descriptor
        metadata = os.fstat(descriptor)
        if not stat.S_ISDIR(metadata.st_mode):
            raise ValueError("path is not a directory")
        if private and stat.S_IMODE(metadata.st_mode) & 0o077:
            raise PermissionError("directory must be owner-only (0700)")
        return descriptor
    except Exception:
        os.close(descriptor)
        raise


def _reject_duplicate_json_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key in rights registry")
        result[key] = value
    return result


def _read_registry(path: Path) -> dict:
    """Read a bounded registry through a no-follow descriptor, not Path.read_text."""
    if not path.is_absolute():
        raise ValueError("rights registry path must be absolute")
    parent_fd = _open_directory_path(path.parent)
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path.name, flags, dir_fd=parent_fd)
        try:
            before = os.fstat(descriptor)
            if not stat.S_ISREG(before.st_mode):
                raise ValueError("rights registry must be a regular file")
            if stat.S_IMODE(before.st_mode) & 0o027:
                raise PermissionError("rights registry must not grant group-write or world access")
            if before.st_size > 8 * 1024 * 1024:
                raise ValueError("rights registry exceeds the 8 MiB safety limit")
            chunks = []
            total = 0
            while True:
                chunk = os.read(descriptor, 1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > 8 * 1024 * 1024:
                    raise ValueError("rights registry exceeds the 8 MiB safety limit")
                chunks.append(chunk)
            after = os.fstat(descriptor)
            if (total != before.st_size or before.st_dev != after.st_dev
                    or before.st_ino != after.st_ino
                    or before.st_mtime_ns != after.st_mtime_ns
                    or before.st_ctime_ns != after.st_ctime_ns):
                raise OSError("rights registry changed while it was being read")
            value = json.loads(b"".join(chunks).decode("utf-8"), object_pairs_hook=_reject_duplicate_json_keys)
            if not isinstance(value, dict):
                raise ValueError("rights registry must be a JSON object")
            return value
        finally:
            os.close(descriptor)
    finally:
        os.close(parent_fd)


def _read_evidence(root_fd: int, relative: str) -> tuple[str, int]:
    if not isinstance(relative, str) or not relative or chr(92) in relative:
        raise ValueError("evidence path is invalid")
    parts = relative.split("/")
    if any(part in {"", ".", ".."} for part in parts) or relative.startswith("/"):
        raise ValueError("evidence path must be a safe relative path")

    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    directory_flags = flags | getattr(os, "O_DIRECTORY", 0)
    current_fd = root_fd
    opened: list[int] = []
    try:
        for part in parts[:-1]:
            next_fd = os.open(part, directory_flags, dir_fd=current_fd)
            directory_meta = os.fstat(next_fd)
            if not stat.S_ISDIR(directory_meta.st_mode):
                os.close(next_fd)
                raise ValueError("evidence path component is not a directory")
            if stat.S_IMODE(directory_meta.st_mode) & 0o077:
                os.close(next_fd)
                raise PermissionError("evidence subdirectories must not grant group or world access")
            opened.append(next_fd)
            current_fd = next_fd
        file_fd = os.open(parts[-1], flags, dir_fd=current_fd)
        opened.append(file_fd)
        before = os.fstat(file_fd)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("evidence target is not a regular file")
        if stat.S_IMODE(before.st_mode) & 0o077:
            raise PermissionError("evidence file must not grant group or world access")
        if before.st_size > _MAX_EVIDENCE_BYTES:
            raise ValueError("evidence file exceeds the 50 MiB safety limit")
        digest = hashlib.sha256()
        total = 0
        while True:
            chunk = os.read(file_fd, 1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > _MAX_EVIDENCE_BYTES:
                raise ValueError("evidence file exceeds the 50 MiB safety limit")
            digest.update(chunk)
        after = os.fstat(file_fd)
        if (total != before.st_size or before.st_dev != after.st_dev
                or before.st_ino != after.st_ino
                or before.st_mtime_ns != after.st_mtime_ns
                or before.st_ctime_ns != after.st_ctime_ns):
            raise OSError("evidence file changed while it was being read")
        return digest.hexdigest(), total
    finally:
        for descriptor in reversed(opened):
            os.close(descriptor)


def audit_evidence_files(registry_path: Path, evidence_root: Path) -> dict:
    root_fd = _open_directory_path(evidence_root, private=True)
    try:
        registry = _read_registry(registry_path)
        if registry.get("schema_version") != 1:
            raise ValueError("unsupported rights registry schema")
        assets = registry.get("assets")
        if not isinstance(assets, list) or not assets:
            raise ValueError("rights registry must contain at least one asset")

        checks = []
        seen = set()
        for entry in assets:
            if not isinstance(entry, dict):
                checks.append({"ok": False, "code": "invalid_entry"})
                continue
            path = entry.get("path")
            evidence_file = entry.get("evidence_file")
            expected = entry.get("evidence_sha256")
            identity = path if isinstance(path, str) else "unknown"
            if identity in seen:
                checks.append({"ok": False, "asset": identity, "code": "duplicate_asset"})
                continue
            seen.add(identity)
            if (not isinstance(evidence_file, str) or not isinstance(expected, str)
                    or not _SHA256.fullmatch(expected)):
                checks.append({"ok": False, "asset": identity, "code": "evidence_manifest_missing"})
                continue
            try:
                actual, size = _read_evidence(root_fd, evidence_file)
                matches = actual == expected
                checks.append({
                    "ok": matches, "asset": identity,
                    "code": "verified" if matches else "sha256_mismatch",
                    "bytes": size,
                })
            except (OSError, ValueError, PermissionError) as exc:
                checks.append({
                    "ok": False, "asset": identity,
                    "code": "evidence_unavailable",
                    "detail": type(exc).__name__,
                })

        passed = sum(item["ok"] for item in checks)
        failed = len(checks) - passed
        return {
            "schema_version": 1,
            "ok": bool(checks) and failed == 0,
            "summary": {"passed": passed, "failed": failed, "total": len(checks)},
            "checks": checks,
            "scope": "Verifies private evidence-file existence, safe descriptor-relative path traversal and SHA-256 integrity; it does not determine legal validity or interpret agreements.",
        }
    finally:
        os.close(root_fd)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", required=True, type=Path)
    parser.add_argument("--evidence-root", required=True, type=Path)
    args = parser.parse_args()
    try:
        report = audit_evidence_files(args.registry, args.evidence_root)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"schema_version": 1, "ok": False,
                          "error": type(exc).__name__}), file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
