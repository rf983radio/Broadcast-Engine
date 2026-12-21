#!/usr/bin/env python3
"""Fail-closed preflight for the RF983 control service host configuration."""
from __future__ import annotations

import argparse
import ipaddress
import os
from pathlib import Path
from typing import Mapping
from urllib.parse import urlsplit


def validate_environment(env: Mapping[str, str] | None = None, check_filesystem: bool = True) -> list[str]:
    values = os.environ if env is None else env
    problems: list[str] = []
    host = values.get("RF983_HOST", "127.0.0.1").strip()
    try:
        if host.lower() != "localhost" and not ipaddress.ip_address(host).is_loopback:
            problems.append("RF983_HOST must be localhost or a loopback IP; keep the operator API private")
    except ValueError:
        problems.append("RF983_HOST must be localhost or a loopback IP; keep the operator API private")

    try:
        port = int(values.get("RF983_PORT", "8783"))
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        problems.append("RF983_PORT must be an integer from 1 to 65535")

    token = values.get("RF983_OPERATOR_TOKEN", "").strip()
    if len(token) < 32 or token.upper().startswith("REPLACE_"):
        problems.append("RF983_OPERATOR_TOKEN must be a private random secret of at least 32 characters")

    cors = values.get("RF983_CORS_ORIGIN", "").strip()
    if cors:
        parsed = urlsplit(cors)
        local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if parsed.scheme != "https" and not local:
            problems.append("RF983_CORS_ORIGIN must use HTTPS outside local development")
        if not parsed.netloc or parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
            problems.append("RF983_CORS_ORIGIN must be an origin only, without a path, query, or fragment")

    if check_filesystem:
        data_dir = Path(values.get("RF983_DATA_DIR", "/var/lib/rf983"))
        state_file = Path(values.get("RF983_STATE_FILE", str(data_dir / "state.json")))
        database = Path(values.get("RF983_AUTOMATION_DB", str(data_dir / "automation.sqlite3")))
        media_root = Path(values.get("RF983_MEDIA_ROOT", str(data_dir / "media")))
        backup_dir = Path(values.get("RF983_BACKUP_DIR", "/var/backups/rf983"))

        if not data_dir.is_dir() or not os.access(data_dir, os.R_OK | os.W_OK | os.X_OK):
            problems.append("RF983_DATA_DIR must exist and be accessible for the service account")
        if not state_file.parent.is_dir() or not os.access(state_file.parent, os.W_OK | os.X_OK):
            problems.append("RF983_STATE_FILE parent directory must exist and be writable")
        if not database.parent.is_dir() or not os.access(database.parent, os.W_OK | os.X_OK):
            problems.append("RF983_AUTOMATION_DB parent directory must exist and be writable")
        if not media_root.is_dir() or not os.access(media_root, os.R_OK | os.X_OK):
            problems.append("RF983_MEDIA_ROOT must exist and be readable")
        # The control API is sandboxed away from the backup directory. The
        # dedicated backup unit owns write access, so only require its presence.
        if not backup_dir.is_dir():
            problems.append("RF983_BACKUP_DIR must exist for the scheduled backup service")

        root = data_dir.resolve()
        for label, path in (("RF983_STATE_FILE", state_file), ("RF983_AUTOMATION_DB", database), ("RF983_MEDIA_ROOT", media_root)):
            try:
                path.resolve().relative_to(root)
            except ValueError:
                problems.append(f"{label} must remain inside RF983_DATA_DIR")

    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-filesystem", action="store_true", help="validate environment values only")
    args = parser.parse_args()
    problems = validate_environment(check_filesystem=not args.skip_filesystem)
    if problems:
        for problem in problems:
            print(f"FAIL: {problem}")
        return 1
    print("OK: RF983 host configuration passed preflight; operator API remains loopback-only.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
