#!/usr/bin/env python3
"""Seal a private launch-evidence bundle with a locally controlled HMAC key.

The key should be kept separately from the evidence directory (ideally offline).
This tool does not create or validate the operational truth of any report.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import PurePosixPath
import secrets
import stat
import sys

MAX_KEY_BYTES = 4096
MIN_KEY_BYTES = 32
MAX_ARTIFACT_BYTES = 64 * 1024 * 1024
MAX_MANIFEST_BYTES = 1024 * 1024
SCHEMA_VERSION = 1
ALGORITHM = "HMAC-SHA256"


def _canonical_json(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def _relative_parts(value: object) -> tuple[str, ...]:
    if not isinstance(value, str) or not value or len(value) > 512:
        raise ValueError("artifact path is missing or invalid")
    if "\\" in value or value.startswith("/"):
        raise ValueError("artifact path must be a safe relative POSIX path")
    path = PurePosixPath(value)
    parts = path.parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise ValueError("artifact path contains an unsafe component")
    if path.as_posix() != value:
        raise ValueError("artifact path is not canonical")
    return parts


def _open_root(path: str) -> int:
    """Open an evidence root while rejecting symlinks in every path component."""
    if not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NOFOLLOW"):
        raise ValueError("platform lacks safe no-follow directory traversal support")
    raw_path = os.fspath(path)
    if not os.path.isabs(raw_path):
        raise ValueError("evidence root path must be absolute")
    components = raw_path.split(os.sep)
    if any(component in (".", "..") for component in components):
        raise ValueError("evidence root path contains an unsafe component")

    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        current_fd = os.open(os.sep, flags)
    except OSError as exc:
        raise ValueError("filesystem root cannot be opened safely") from exc
    try:
        for component in (part for part in components if part):
            try:
                next_fd = os.open(component, flags, dir_fd=current_fd)
            except OSError as exc:
                raise ValueError(
                    "evidence root must not contain symlink or non-directory components"
                ) from exc
            os.close(current_fd)
            current_fd = next_fd

        info = os.fstat(current_fd)
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError("evidence root is not a directory")
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError("evidence root must be operator-owned and private")
        result_fd = current_fd
        current_fd = -1
        return result_fd
    finally:
        if current_fd >= 0:
            os.close(current_fd)


def _open_relative(root_fd: int, value: str) -> int:
    parts = _relative_parts(value)
    current_fd = os.dup(root_fd)
    try:
        for component in parts[:-1]:
            next_fd = os.open(
                component,
                os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=current_fd,
            )
            os.close(current_fd)
            current_fd = next_fd
        return os.open(
            parts[-1],
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
            dir_fd=current_fd,
        )
    except OSError as exc:
        raise ValueError("evidence artifact is missing or uses a symlink/non-directory path") from exc
    finally:
        os.close(current_fd)


def _signature(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _read_artifact(root_fd: int, relative_path: str) -> tuple[int, str]:
    fd = _open_relative(root_fd, relative_path)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("evidence artifact must be a regular file")
        if before.st_nlink != 1:
            raise ValueError("evidence artifact must not have additional hard links")
        if before.st_uid != os.geteuid() or stat.S_IMODE(before.st_mode) & 0o077:
            raise ValueError("evidence artifact must be operator-owned and private")
        if before.st_size <= 0 or before.st_size > MAX_ARTIFACT_BYTES:
            raise ValueError("evidence artifact is empty or exceeds the size limit")
        digest = hashlib.sha256()
        total = 0
        while True:
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_ARTIFACT_BYTES:
                raise ValueError("evidence artifact exceeds the size limit")
            digest.update(chunk)
        after = os.fstat(fd)
        if _signature(before) != _signature(after) or total != before.st_size:
            raise ValueError("evidence artifact changed while being hashed")
        return total, digest.hexdigest()
    finally:
        os.close(fd)


def _ensure_key_outside_root(root: str, key_path: str) -> None:
    """Keep the HMAC secret outside the directory whose contents it authenticates."""
    root_real = os.path.realpath(root)
    key_real = os.path.realpath(key_path)
    try:
        common = os.path.commonpath((root_real, key_real))
    except ValueError as exc:
        raise ValueError("signing key must be outside the evidence root") from exc
    if os.path.normcase(common) == os.path.normcase(root_real):
        raise ValueError("signing key must be outside the evidence root")


def _read_key(path: str) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise ValueError("signing key is missing or is a symlink") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("signing key must be a regular file")
        if info.st_uid != os.geteuid():
            raise ValueError("signing key must be owned by the current operator")
        if info.st_nlink != 1:
            raise ValueError("signing key must not have additional hard links")
        if stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError("signing key permissions must not allow group or other access")
        if not MIN_KEY_BYTES <= info.st_size <= MAX_KEY_BYTES:
            raise ValueError("signing key must contain 32 to 4096 bytes")
        data = bytearray()
        while len(data) <= MAX_KEY_BYTES:
            chunk = os.read(fd, MAX_KEY_BYTES + 1 - len(data))
            if not chunk:
                break
            data.extend(chunk)
        if _signature(info) != _signature(os.fstat(fd)) or len(data) != info.st_size:
            raise ValueError("signing key changed while being read")
        if not MIN_KEY_BYTES <= len(data) <= MAX_KEY_BYTES:
            raise ValueError("signing key must contain 32 to 4096 bytes")
        return bytes(data)
    finally:
        os.close(fd)


def _manifest_name(value: str) -> str:
    parts = _relative_parts(value)
    if len(parts) != 1:
        raise ValueError("manifest must be a filename directly inside the evidence root")
    return parts[0]


def _atomic_private_write(root_fd: int, name: str, payload: bytes) -> None:
    temp_name = ".rf983-seal-" + secrets.token_hex(12) + ".tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(temp_name, flags, 0o600, dir_fd=root_fd)
    try:
        remaining = memoryview(payload)
        while remaining:
            try:
                written = os.write(fd, remaining)
            except InterruptedError:
                continue
            if written <= 0:
                raise OSError("short write while creating evidence manifest")
            remaining = remaining[written:]
        os.fsync(fd)
        os.fchmod(fd, 0o600)
    except Exception:
        try:
            os.unlink(temp_name, dir_fd=root_fd)
        except OSError:
            pass
        raise
    finally:
        os.close(fd)
    try:
        os.replace(temp_name, name, src_dir_fd=root_fd, dst_dir_fd=root_fd)
        os.fsync(root_fd)
    except Exception:
        try:
            os.unlink(temp_name, dir_fd=root_fd)
        except OSError:
            pass
        raise



def read_artifact_bytes(root: str, relative_path: str) -> bytes:
    """Read one private evidence file through pinned, no-follow directory descriptors."""
    root_fd = _open_root(root)
    try:
        fd = _open_relative(root_fd, relative_path)
        try:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode):
                raise ValueError("evidence artifact must be a regular file")
            if before.st_nlink != 1:
                raise ValueError("evidence artifact must not have additional hard links")
            if before.st_uid != os.geteuid() or stat.S_IMODE(before.st_mode) & 0o077:
                raise ValueError("evidence artifact must be operator-owned and private")
            if before.st_size <= 0 or before.st_size > MAX_ARTIFACT_BYTES:
                raise ValueError("evidence artifact is empty or exceeds the size limit")
            data = bytearray()
            while len(data) <= MAX_ARTIFACT_BYTES:
                chunk = os.read(fd, min(1024 * 1024, MAX_ARTIFACT_BYTES + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
            after = os.fstat(fd)
            if _signature(before) != _signature(after) or len(data) != before.st_size:
                raise ValueError("evidence artifact changed while being read")
            return bytes(data)
        finally:
            os.close(fd)
    finally:
        os.close(root_fd)


def _ensure_key_outside_root(root: str, key_path: str) -> None:
    """Reject signing keys stored anywhere inside the evidence bundle."""
    root_real = os.path.realpath(root)
    key_real = os.path.realpath(key_path)
    try:
        common = os.path.commonpath((root_real, key_real))
    except ValueError as exc:
        raise ValueError("signing key must be outside the evidence root") from exc
    if os.path.normcase(common) == os.path.normcase(root_real):
        raise ValueError("signing key must be outside the evidence root")


def seal_bundle(root: str, key_path: str, artifact_paths: list[str], manifest_name: str) -> dict:
    if not artifact_paths:
        raise ValueError("at least one evidence artifact is required")
    if len(artifact_paths) > 256:
        raise ValueError("evidence bundle cannot contain more than 256 artifacts")
    name = _manifest_name(manifest_name)
    paths = [_relative_parts(item) for item in artifact_paths]
    canonical_paths = ["/".join(item) for item in paths]
    if len(set(canonical_paths)) != len(canonical_paths):
        raise ValueError("duplicate evidence artifact path")
    if name in canonical_paths:
        raise ValueError("manifest cannot be included as its own artifact")
    _ensure_key_outside_root(root, key_path)
    key = _read_key(key_path)
    root_fd = _open_root(root)
    try:
        files = []
        for path in sorted(canonical_paths):
            size, digest = _read_artifact(root_fd, path)
            files.append({"path": path, "bytes": size, "sha256": digest})
        payload = {
            "schema_version": SCHEMA_VERSION,
            "algorithm": ALGORITHM,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "files": files,
        }
        signature = hmac.new(key, _canonical_json(payload), hashlib.sha256).hexdigest()
        document = dict(payload, signature=signature)
        encoded = json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False).encode("utf-8") + b"\n"
        if len(encoded) > MAX_MANIFEST_BYTES:
            raise ValueError("evidence manifest exceeds the size limit")
        _atomic_private_write(root_fd, name, encoded)
        return {"ok": True, "decision": "SEALED", "artifact_count": len(files), "manifest": name}
    finally:
        os.close(root_fd)


def verify_bundle(root: str, key_path: str, manifest_name: str) -> dict:
    name = _manifest_name(manifest_name)
    _ensure_key_outside_root(root, key_path)
    key = _read_key(key_path)
    root_fd = _open_root(root)
    try:
        fd = _open_relative(root_fd, name)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size <= 0 or info.st_size > MAX_MANIFEST_BYTES:
                raise ValueError("evidence manifest is not a bounded regular file")
            if info.st_nlink != 1:
                raise ValueError("evidence manifest must not have additional hard links")
            if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
                raise ValueError("evidence manifest must be operator-owned and private")
            raw = bytearray()
            while len(raw) <= MAX_MANIFEST_BYTES:
                chunk = os.read(fd, min(65536, MAX_MANIFEST_BYTES + 1 - len(raw)))
                if not chunk:
                    break
                raw.extend(chunk)
            if _signature(info) != _signature(os.fstat(fd)) or len(raw) != info.st_size:
                raise ValueError("evidence manifest changed while being read")
        finally:
            os.close(fd)
        try:
            document = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("evidence manifest is not valid UTF-8 JSON") from exc
        if not isinstance(document, dict) or set(document) != {
            "schema_version", "algorithm", "created_at", "files", "signature"
        }:
            raise ValueError("evidence manifest schema is invalid")
        signature = document.get("signature")
        if not isinstance(signature, str) or len(signature) != 64 or any(ch not in "0123456789abcdef" for ch in signature):
            raise ValueError("evidence manifest signature is malformed")
        payload = {key_name: value for key_name, value in document.items() if key_name != "signature"}
        expected = hmac.new(key, _canonical_json(payload), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError("evidence manifest signature does not match")
        if payload.get("schema_version") != SCHEMA_VERSION or payload.get("algorithm") != ALGORITHM:
            raise ValueError("evidence manifest version or algorithm is unsupported")
        created = payload.get("created_at")
        if not isinstance(created, str) or not created:
            raise ValueError("evidence manifest timestamp is invalid")
        try:
            parsed = datetime.fromisoformat(created.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("evidence manifest timestamp is invalid") from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError("evidence manifest timestamp must include a timezone")
        files = payload.get("files")
        if not isinstance(files, list) or not files or len(files) > 256:
            raise ValueError("evidence manifest file list is invalid")
        seen = set()
        for item in files:
            if not isinstance(item, dict) or set(item) != {"path", "bytes", "sha256"}:
                raise ValueError("evidence manifest contains a malformed file entry")
            path = item.get("path")
            parts = _relative_parts(path)
            canonical = "/".join(parts)
            if canonical in seen or canonical == name:
                raise ValueError("evidence manifest contains duplicate or recursive paths")
            seen.add(canonical)
            size = item.get("bytes")
            digest = item.get("sha256")
            if isinstance(size, bool) or not isinstance(size, int) or size <= 0 or size > MAX_ARTIFACT_BYTES:
                raise ValueError("evidence manifest contains an invalid file size")
            if not isinstance(digest, str) or len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
                raise ValueError("evidence manifest contains an invalid SHA-256 digest")
            actual_size, actual_digest = _read_artifact(root_fd, canonical)
            if actual_size != size or not hmac.compare_digest(actual_digest, digest):
                raise ValueError("evidence artifact does not match its sealed digest")
        if [item["path"] for item in files] != sorted(seen):
            raise ValueError("evidence manifest file list is not canonical")
        return {
            "ok": True, "decision": "VERIFIED", "artifact_count": len(files),
            "manifest": name, "created_at": created,
            "artifacts": [item["path"] for item in files],
            "artifact_records": files,
        }
    finally:
        os.close(root_fd)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("seal", "verify"))
    parser.add_argument("--root", required=True, help="private evidence bundle directory")
    parser.add_argument("--key", required=True, help="separate owner-only HMAC key file")
    parser.add_argument("--manifest", default="evidence-seal.json")
    parser.add_argument("--artifact", action="append", default=[], help="bundle-relative artifact path; repeat for each file")
    args = parser.parse_args()
    try:
        if args.command == "seal":
            result = seal_bundle(args.root, args.key, args.artifact, args.manifest)
        else:
            if args.artifact:
                raise ValueError("--artifact is valid only with the seal command")
            result = verify_bundle(args.root, args.key, args.manifest)
    except (OSError, ValueError) as exc:
        print("FAIL: " + str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
