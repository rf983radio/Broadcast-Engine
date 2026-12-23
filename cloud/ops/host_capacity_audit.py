#!/usr/bin/env python3
"""Read-only Linux host capacity audit for RF983 CLOUD production preparation."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import stat
import sys

DEFAULT_MIN_FREE_BYTES = 1024 ** 3
DEFAULT_MIN_AVAILABLE_MEMORY_BYTES = 1024 ** 3
MEMINFO = Path("/proc/meminfo")


def available_memory_bytes(meminfo_path: Path = MEMINFO) -> int:
    """Return Linux MemAvailable in bytes; fail closed when unavailable."""
    try:
        lines = meminfo_path.read_text(encoding="ascii").splitlines()
    except (OSError, UnicodeError) as exc:
        raise ValueError("Linux memory availability could not be read.") from exc
    for line in lines:
        fields = line.split()
        if len(fields) >= 3 and fields[0] == "MemAvailable:":
            if not fields[1].isdigit() or fields[2] != "kB":
                break
            return int(fields[1]) * 1024
    raise ValueError("MemAvailable is missing or malformed in host memory information.")


def _open_directory_no_symlinks(path: Path) -> int:
    """Open every component with O_NOFOLLOW, avoiding symlink traversal races."""
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("path must be absolute and contain no parent traversal")
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
        raise ValueError("secure no-follow directory inspection requires POSIX support")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptor = os.open(path.anchor, flags)
    try:
        for component in path.parts[1:]:
            if component in {"", ".", ".."}:
                raise ValueError("path contains an unsafe component")
            next_descriptor = os.open(component, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = next_descriptor
        return descriptor
    except Exception:
        os.close(descriptor)
        raise


def audit_host_capacity(
    paths: list[str | Path],
    *,
    min_free_bytes: int = DEFAULT_MIN_FREE_BYTES,
    min_available_memory_bytes: int = DEFAULT_MIN_AVAILABLE_MEMORY_BYTES,
    meminfo_path: Path = MEMINFO,
) -> dict:
    """Inspect existing directories and available memory without modifying the host."""
    for label, value in (
        ("minimum free bytes", min_free_bytes),
        ("minimum available memory bytes", min_available_memory_bytes),
    ):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"{label} must be a non-negative integer.")
    if not paths:
        raise ValueError("At least one existing storage path must be supplied.")

    checks: list[dict] = []
    storage: list[dict] = []
    seen: set[tuple[int, int]] = set()
    for raw_path in paths:
        path = Path(raw_path)
        label = str(path)
        item = {"path": label, "ok": False}
        try:
            descriptor = _open_directory_no_symlinks(path)
            try:
                info = os.fstat(descriptor)
                if not stat.S_ISDIR(info.st_mode):
                    raise ValueError("path must be a directory")
                identity = (info.st_dev, info.st_ino)
                if identity in seen:
                    raise ValueError("duplicate storage directory")
                seen.add(identity)
                usage = os.fstatvfs(descriptor)
            finally:
                os.close(descriptor)
            available = usage.f_bavail * usage.f_frsize
            total = usage.f_blocks * usage.f_frsize
            item.update({
                "ok": available >= min_free_bytes,
                "available_bytes": available,
                "total_bytes": total,
                "filesystem_device": info.st_dev,
                "detail": (
                    "available capacity meets the configured minimum"
                    if available >= min_free_bytes
                    else "available capacity is below the configured minimum"
                ),
            })
        except (OSError, ValueError):
            item["detail"] = "path is missing, unsafe, duplicated or cannot be inspected"
        storage.append(item)
        checks.append({"name": f"storage:{label}", "ok": item["ok"], "detail": item["detail"]})

    try:
        available = available_memory_bytes(meminfo_path)
        memory_ok = available >= min_available_memory_bytes
        memory_detail = (
            "available memory meets the configured minimum"
            if memory_ok else "available memory is below the configured minimum"
        )
        memory = {"ok": memory_ok, "available_bytes": available, "detail": memory_detail}
    except ValueError:
        memory = {"ok": False, "available_bytes": None,
                  "detail": "available memory could not be measured"}
    checks.append({"name": "memory", "ok": memory["ok"], "detail": memory["detail"]})
    failed = sum(not check["ok"] for check in checks)
    return {
        "schema_version": 1,
        "ready": failed == 0,
        "failed": failed,
        "checks": checks,
        "minimum_free_bytes": min_free_bytes,
        "minimum_available_memory_bytes": min_available_memory_bytes,
        "storage": storage,
        "memory": memory,
        "scope": (
            "read-only point-in-time capacity inspection; does not provision storage, "
            "measure sustained performance, verify redundancy, or certify RF983 radio workloads"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", action="append", required=True,
                        help="existing absolute storage directory to inspect; repeat for each mount")
    parser.add_argument("--min-free-bytes", type=int, default=DEFAULT_MIN_FREE_BYTES)
    parser.add_argument("--min-available-memory-bytes", type=int,
                        default=DEFAULT_MIN_AVAILABLE_MEMORY_BYTES)
    parser.add_argument("--meminfo", type=Path, default=MEMINFO,
                        help=argparse.SUPPRESS)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        report = audit_host_capacity(
            args.path, min_free_bytes=args.min_free_bytes,
            min_available_memory_bytes=args.min_available_memory_bytes,
            meminfo_path=args.meminfo,
        )
    except ValueError as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, sort_keys=True))
    else:
        for check in report["checks"]:
            print(f'{"PASS" if check["ok"] else "BLOCKED"}: {check["name"]}: {check["detail"]}')
        print(f'RF983 CLOUD host capacity: {"READY" if report["ready"] else "BLOCKED"} '
              f'({len(report["checks"]) - report["failed"]}/{len(report["checks"])} checks passed).')
        print(report["scope"] + ".")
    return 0 if report["ready"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
