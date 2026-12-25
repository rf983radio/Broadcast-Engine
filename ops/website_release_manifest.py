#!/usr/bin/env python3
"""Create and verify a deterministic integrity manifest for a deployed RF983 website."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

MANIFEST_NAME = "rf983-release-manifest.json"
_SHA = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_MAX_FILES = 4096
_MAX_FILE_BYTES = 64 * 1024 * 1024
_MAX_TOTAL_BYTES = 512 * 1024 * 1024
_CHUNK = 1024 * 1024
_MAX_MANIFEST_FUTURE_SKEW_SECONDS = 300


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("release manifest contains duplicate JSON object keys")
        result[key] = value
    return result


def _root(path: Path) -> Path:
    if not path.is_absolute():
        raise ValueError("site root must be an absolute path")
    for component in (path, *path.parents):
        if component.is_symlink():
            raise PermissionError("site root path must not contain symbolic links")
    if not path.is_dir():
        raise ValueError("site root must be an existing directory")
    return path


def _read_regular(path: Path, limit: int) -> tuple[bytes, int]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("manifest input must be a regular file")
        if info.st_size > limit:
            raise ValueError("manifest input exceeds the supported size limit")
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, min(_CHUNK, limit + 1 - total))
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise ValueError("manifest input exceeds the supported size limit")
            chunks.append(chunk)
        return b"".join(chunks), total
    finally:
        os.close(fd)


def _files(root: Path) -> list[tuple[str, Path]]:
    found: list[tuple[str, Path]] = []
    for current, dirs, files in os.walk(root, topdown=True, followlinks=False):
        base = Path(current)
        for name in list(dirs):
            child = base / name
            if child.is_symlink():
                raise PermissionError("website release contains a symbolic-link directory")
            if not child.is_dir():
                raise ValueError("website release contains a non-directory path")
        for name in files:
            child = base / name
            relative = child.relative_to(root).as_posix()
            if relative == MANIFEST_NAME:
                if child.is_symlink():
                    raise PermissionError("release manifest must not be a symbolic link")
                continue
            if child.is_symlink():
                raise PermissionError("website release contains a symbolic-link file")
            if not child.is_file():
                raise ValueError("website release contains a non-regular file")
            pure = PurePosixPath(relative)
            if pure.is_absolute() or any(part in ("", ".", "..") for part in pure.parts):
                raise ValueError("website release contains an unsafe relative path")
            found.append((relative, child))
            if len(found) > _MAX_FILES:
                raise ValueError("website release contains too many files")
    found.sort(key=lambda item: item[0])
    return found


def build_manifest(site_root: Path, source_revision: str) -> dict:
    root = _root(site_root)
    if not isinstance(source_revision, str) or not _SHA.fullmatch(source_revision):
        raise ValueError("source revision must be a full 40- or 64-character lowercase Git SHA")
    entries = []
    total = 0
    for relative, path in _files(root):
        data, size = _read_regular(path, _MAX_FILE_BYTES)
        total += size
        if total > _MAX_TOTAL_BYTES:
            raise ValueError("website release exceeds the total size limit")
        entries.append({
            "path": relative,
            "bytes": size,
            "sha256": hashlib.sha256(data).hexdigest(),
        })
    if not entries:
        raise ValueError("website release contains no files")
    return {
        "schema_version": 1,
        "source_revision": source_revision,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "file_count": len(entries),
        "total_bytes": total,
        "files": entries,
    }


def write_manifest(site_root: Path, source_revision: str) -> dict:
    root = _root(site_root)
    manifest = build_manifest(root, source_revision)
    target = root / MANIFEST_NAME
    if target.is_symlink():
        raise PermissionError("release manifest must not be a symbolic link")
    fd, temporary = tempfile.mkstemp(prefix=".rf983-manifest-", dir=root)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(manifest, stream, ensure_ascii=False, sort_keys=True, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
            os.fchmod(stream.fileno(), 0o644)
        os.replace(temporary, target)
        directory_fd = os.open(root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise
    return {"ok": True, "file_count": manifest["file_count"],
            "total_bytes": manifest["total_bytes"],
            "source_revision": source_revision}


def verify_manifest(site_root: Path, expected_source_revision: str | None = None) -> dict:
    root = _root(site_root)
    target = root / MANIFEST_NAME
    checks = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    try:
        raw, _ = _read_regular(target, 2 * 1024 * 1024)
        manifest = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_json_object)
        expected_fields = {"schema_version", "source_revision", "generated_at",
                           "file_count", "total_bytes", "files"}
        if (not isinstance(manifest, dict)
                or isinstance(manifest.get("schema_version"), bool)
                or not isinstance(manifest.get("schema_version"), int)
                or manifest.get("schema_version") != 1
                or set(manifest) != expected_fields):
            raise ValueError("release manifest schema is unsupported or contains unknown fields")

        revision = manifest.get("source_revision")
        if not isinstance(revision, str) or not _SHA.fullmatch(revision):
            raise ValueError("release manifest source revision is invalid")
        if expected_source_revision is not None:
            if (not isinstance(expected_source_revision, str)
                    or not _SHA.fullmatch(expected_source_revision)):
                raise ValueError("expected source revision must be a full lowercase Git SHA")
            if revision != expected_source_revision:
                raise ValueError("release manifest source revision differs from the approved release")

        generated_at = manifest.get("generated_at")
        if not isinstance(generated_at, str) or not generated_at or len(generated_at) > 64:
            raise ValueError("release manifest generation timestamp is invalid")
        try:
            generated = datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("release manifest generation timestamp is invalid") from exc
        if generated.tzinfo is None or generated.utcoffset() is None:
            raise ValueError("release manifest generation timestamp must include a timezone")
        if generated.astimezone(timezone.utc) > (
            datetime.now(timezone.utc) + timedelta(seconds=_MAX_MANIFEST_FUTURE_SKEW_SECONDS)
        ):
            raise ValueError("release manifest generation timestamp is in the future")

        entries = manifest.get("files")
        if not isinstance(entries, list) or not entries:
            raise ValueError("release manifest file list is invalid")
        declared = {}
        total_declared = 0
        previous = None
        for item in entries:
            if not isinstance(item, dict) or set(item) != {"path", "bytes", "sha256"}:
                raise ValueError("release manifest entry is invalid or contains unknown fields")
            path, size, digest = item.get("path"), item.get("bytes"), item.get("sha256")
            if (not isinstance(path, str) or not path or
                    isinstance(size, bool) or not isinstance(size, int) or size < 0 or
                    not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
                raise ValueError("release manifest entry is malformed")
            pure = PurePosixPath(path)
            if pure.is_absolute() or any(part in ("", ".", "..") for part in pure.parts) or pure.as_posix() != path:
                raise ValueError("release manifest contains an unsafe path")
            if path == MANIFEST_NAME or path in declared or (previous is not None and path <= previous):
                raise ValueError("release manifest paths are duplicated or unsorted")
            declared[path] = (size, digest)
            total_declared += size
            previous = path
            if len(declared) > _MAX_FILES or total_declared > _MAX_TOTAL_BYTES:
                raise ValueError("release manifest exceeds supported limits")

        file_count = manifest.get("file_count")
        total_bytes = manifest.get("total_bytes")
        if (isinstance(file_count, bool) or not isinstance(file_count, int)
                or file_count != len(declared)
                or isinstance(total_bytes, bool) or not isinstance(total_bytes, int)
                or total_bytes != total_declared):
            raise ValueError("release manifest totals do not match its entries")

        actual = _files(root)
        actual_names = {name for name, _ in actual}
        if actual_names != set(declared):
            raise ValueError("deployed website file set differs from the release manifest")
        for relative, path in actual:
            data, size = _read_regular(path, _MAX_FILE_BYTES)
            expected_size, expected_hash = declared[relative]
            if size != expected_size or hashlib.sha256(data).hexdigest() != expected_hash:
                raise ValueError("deployed website file content differs from the release manifest")

        add("release_manifest_integrity", True,
            "all " + str(len(declared)) + " deployed files match the recorded release snapshot")
        add("release_manifest_revision", True,
            "manifest records a full source Git revision")
        if expected_source_revision is not None:
            add("release_manifest_expected_revision", True,
                "manifest source revision matches the approved release commit")
        return {"ok": True, "decision": "GO", "source_revision": revision,
                "generated_at": generated_at, "file_count": len(declared),
                "total_bytes": total_declared, "checks": checks}
    except (OSError, UnicodeError, ValueError, TypeError, json.JSONDecodeError) as exc:
        add("release_manifest_integrity", False,
            "release manifest is missing, malformed, unsafe or does not match deployed files (" +
            type(exc).__name__ + ")")
        add("release_manifest_revision", False, "verified source revision is unavailable")
        if expected_source_revision is not None:
            add("release_manifest_expected_revision", False,
                "manifest source revision does not match the approved release commit")
        return {"ok": False, "decision": "NO_GO", "file_count": 0,
                "total_bytes": 0, "checks": checks}



def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-root", required=True, help="absolute deployed website document root")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="create a release snapshot manifest")
    mode.add_argument("--verify", action="store_true", help="verify files against the existing manifest")
    parser.add_argument("--source-revision", help="full Git commit SHA required with --write")
    parser.add_argument("--expected-source-revision",
                        help="require this exact full Git SHA with --verify")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        if args.write:
            if not args.source_revision:
                parser.error("--source-revision is required with --write")
            if args.expected_source_revision is not None:
                parser.error("--expected-source-revision is only valid with --verify")
            report = write_manifest(Path(args.site_root), args.source_revision)
        else:
            if args.source_revision is not None:
                parser.error("--source-revision is only valid with --write")
            report = verify_manifest(Path(args.site_root), args.expected_source_revision)
    except (OSError, ValueError) as exc:
        print("RF983 website release manifest could not run (" + type(exc).__name__ + ")", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("RF983 WEBSITE RELEASE MANIFEST: " + ("GO" if report["ok"] else "NO_GO"))
        for check in report.get("checks", []):
            print(("[PASS] " if check["ok"] else "[FAIL] ") + check["name"] + ": " + check["detail"])
        if report.get("source_revision"):
            print("Source revision: " + report["source_revision"])
        print("Files: " + str(report.get("file_count", 0)))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
