#!/usr/bin/env python3
"""Read-only audit of RF983 host secret-file and persistent-directory permissions."""
from __future__ import annotations

import argparse
import json
import os
import pwd
import grp
import stat
import sys
from pathlib import Path
from typing import Callable, Mapping

from self_hosted_preflight import _private_icecast_url

DEFAULT_ENV = Path("/etc/rf983/rf983.env")
DEFAULT_PATHS = {
    "data_directory": (Path("/var/lib/rf983"), 0o750),
    "media_directory": (Path("/var/lib/rf983/media"), 0o750),
    "backup_directory": (Path("/var/backups/rf983"), 0o700),
    "media_backup_directory": (Path("/var/backups/rf983/media"), 0o700),
    "log_directory": (Path("/var/log/rf983"), 0o750),
}


def _safe_stat(path: Path, stat_fn: Callable) -> os.stat_result:
    """Reject symlinks in every existing path component, including parents."""
    absolute = path.absolute()
    current = Path(absolute.anchor)
    for part in absolute.parts[1:]:
        current = current / part
        info = stat_fn(current)
        if stat.S_ISLNK(info.st_mode):
            raise ValueError("path contains a symbolic link")
    return stat_fn(absolute)


def audit_host_permissions(
    *,
    env_file: str | Path = DEFAULT_ENV,
    directories: Mapping[str, tuple[str | Path, int]] | None = None,
    expected_env_uid: int = 0,
    expected_env_gid: int | None = None,
    expected_dir_uid: int | None = None,
    expected_dir_gid: int | None = None,
    stat_fn: Callable = os.lstat,
    read_text: Callable = Path.read_text,
) -> dict:
    """Check ownership, modes, path safety and secret configuration without disclosure."""
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    env_path = Path(env_file)
    env_values: dict[str, str] = {}
    try:
        info = _safe_stat(env_path, stat_fn)
        mode = stat.S_IMODE(info.st_mode)
        regular = stat.S_ISREG(info.st_mode)
        owner_ok = info.st_uid == expected_env_uid
        group_ok = expected_env_gid is None or info.st_gid == expected_env_gid
        mode_ok = mode == 0o640
        add("environment_file_type", regular, "environment file is a regular file" if regular else "environment file must be a regular file")
        add("environment_file_owner", owner_ok, "environment file has the required owner" if owner_ok else "environment file must be root-owned")
        add("environment_file_group", group_ok, "environment file has the required service group" if group_ok else "environment file has an unexpected group")
        add("environment_file_mode", mode_ok, "environment file mode is 0640" if mode_ok else "environment file must have exact mode 0640")
        if regular:
            for raw in read_text(env_path, encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                env_values[key.strip()] = value.strip().strip("\"'") 
    except (OSError, UnicodeError, ValueError):
        for name in ("environment_file_type", "environment_file_owner",
                     "environment_file_group", "environment_file_mode"):
            add(name, False, "environment file is missing, unreadable or has an unsafe path")

    token = env_values.get("RF983_OPERATOR_TOKEN", "")
    token_ok = len(token) >= 32 and not token.upper().startswith("REPLACE_")
    add("operator_token_configured", token_ok,
        "operator token is configured with the minimum length" if token_ok
        else "operator token is missing, a placeholder or shorter than 32 characters")

    source = env_values.get("RF983_ICECAST_SOURCE_URL", "")
    source_ok = _private_icecast_url(source)
    add("icecast_source_private", source_ok,
        "Icecast source points to an RF983-controlled local/private endpoint"
        if source_ok else "Icecast source must use a credentialed local/private endpoint")

    paths = DEFAULT_PATHS if directories is None else directories
    for name, (raw_path, required_mode) in paths.items():
        path = Path(raw_path)
        try:
            info = _safe_stat(path, stat_fn)
            directory_ok = stat.S_ISDIR(info.st_mode)
            owner_ok = expected_dir_uid is None or info.st_uid == expected_dir_uid
            group_ok = expected_dir_gid is None or info.st_gid == expected_dir_gid
            mode = stat.S_IMODE(info.st_mode)
            mode_ok = mode == required_mode
            add(f"{name}_type", directory_ok, f"{name} is a real directory" if directory_ok else f"{name} must be a directory")
            add(f"{name}_owner", owner_ok, f"{name} has the required owner" if owner_ok else f"{name} has an unexpected owner")
            add(f"{name}_group", group_ok, f"{name} has the required group" if group_ok else f"{name} has an unexpected group")
            add(f"{name}_mode", mode_ok, f"{name} permissions are {required_mode:04o}" if mode_ok else f"{name} permissions must be {required_mode:04o}")
        except (OSError, ValueError):
            for suffix in ("type", "owner", "group", "mode"):
                add(f"{name}_{suffix}", False, f"{name} is missing or has an unsafe path")

    failed = sum(not item["ok"] for item in checks)
    return {
        "schema_version": 1,
        "ok": failed == 0,
        "passed": len(checks) - failed,
        "failed": failed,
        "checks": checks,
        "scope": "read-only file ownership, permission and local-secret configuration audit; does not inspect secret values, modify files, or certify network security",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV)
    parser.add_argument("--data-dir", type=Path, default=Path("/var/lib/rf983"))
    parser.add_argument("--media-dir", type=Path, default=Path("/var/lib/rf983/media"))
    parser.add_argument("--backup-dir", type=Path, default=Path("/var/backups/rf983"))
    parser.add_argument("--media-backup-dir", type=Path, default=Path("/var/backups/rf983/media"))
    parser.add_argument("--log-dir", type=Path, default=Path("/var/log/rf983"))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    paths = {
        "data_directory": (args.data_dir, 0o750),
        "media_directory": (args.media_dir, 0o750),
        "backup_directory": (args.backup_dir, 0o700),
        "media_backup_directory": (args.media_backup_dir, 0o700),
        "log_directory": (args.log_dir, 0o750),
    }
    try:
        service_user = pwd.getpwnam("rf983")
        service_group = grp.getgrnam("rf983")
    except KeyError:
        print("RF983 service account/group is missing; run host bootstrap first.", file=sys.stderr)
        return 2
    report = audit_host_permissions(
        env_file=args.env_file, directories=paths,
        expected_env_uid=0, expected_env_gid=service_group.gr_gid,
        expected_dir_uid=service_user.pw_uid, expected_dir_gid=service_group.gr_gid,
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for item in report["checks"]:
            print(f"[{'PASS' if item['ok'] else 'FAIL'}] {item['name']}: {item['detail']}")
        print(f"Summary: {report['passed']} passed, {report['failed']} failed")
        print(report["scope"])
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
