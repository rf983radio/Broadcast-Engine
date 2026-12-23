#!/usr/bin/env python3
"""Take a bounded, race-detecting snapshot of a private RF983 audit JSONL file."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import stat
import sys

MAX_AUDIT_BYTES = 16 * 1024 * 1024
CHUNK_BYTES = 64 * 1024


class SnapshotError(ValueError):
    """The audit source cannot be copied as a stable private snapshot."""


def _open_source(path: Path) -> int:
    if not path.is_absolute() or not path.name or ".." in path.parts:
        raise SnapshotError("Audit source path must be absolute and canonical.")
    if os.name != "posix" or not all(hasattr(os, name) for name in ("O_NOFOLLOW", "O_DIRECTORY")):
        raise SnapshotError("Secure descriptor-relative audit snapshots require POSIX no-follow support.")
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory_fd = None
    try:
        directory_fd = os.open("/", directory_flags)
        for component in path.parts[1:-1]:
            if component in {"", ".", ".."}:
                raise SnapshotError("Audit source path contains an unsafe component.")
            next_fd = os.open(component, directory_flags, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = next_fd
        return os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0),
                       dir_fd=directory_fd)
    except OSError as exc:
        raise SnapshotError("Audit source path could not be opened without following links.") from exc
    finally:
        if directory_fd is not None:
            os.close(directory_fd)


def snapshot_audit(source: Path, destination: Path, max_bytes: int = MAX_AUDIT_BYTES) -> int:
    if max_bytes < 0 or max_bytes > MAX_AUDIT_BYTES:
        raise SnapshotError("Audit snapshot size limit is invalid.")
    descriptor = _open_source(source)
    try:
        before = os.fstat(descriptor)
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                or before.st_uid != os.geteuid() or stat.S_IMODE(before.st_mode) & 0o077):
            raise SnapshotError("Audit source must be an owner-only, single-link regular file.")
        if before.st_size > max_bytes:
            raise SnapshotError("Audit source exceeds the configured size limit.")
        chunks: list[bytes] = []
        total = 0
        while total < before.st_size:
            chunk = os.read(descriptor, min(CHUNK_BYTES, before.st_size - total))
            if not chunk:
                raise SnapshotError("Audit source ended before its initial size.")
            chunks.append(chunk)
            total += len(chunk)
        after = os.fstat(descriptor)
        identity_before = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns,
                           before.st_ctime_ns, before.st_nlink, before.st_uid, before.st_mode)
        identity_after = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns,
                          after.st_ctime_ns, after.st_nlink, after.st_uid, after.st_mode)
        if identity_before != identity_after or total != before.st_size:
            raise SnapshotError("Audit source changed while its snapshot was being read.")
    finally:
        os.close(descriptor)

    output_fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                        getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(output_fd, "wb") as output:
            for chunk in chunks:
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return total


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        copied = snapshot_audit(args.source, args.destination)
    except (OSError, SnapshotError) as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 2
    print(f"PASS: stable private audit snapshot created ({copied} bytes).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
