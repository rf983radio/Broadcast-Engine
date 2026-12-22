#!/usr/bin/env python3
"""Fail-closed preflight for the RF983 control service host configuration."""
from __future__ import annotations

import argparse
import ipaddress
import os
import re
from pathlib import Path
from typing import Mapping
from urllib.parse import urlsplit


def _is_placeholder_or_nonpublic_hostname(host: str) -> bool:
    normalized = host.rstrip(".").lower()
    placeholders = {
        "example.com", "example.net", "example.org", "example",
        "invalid", "localhost", "local", "internal", "test",
        "your-domain", "your-host", "change-me", "changeme",
    }
    labels = normalized.split(".")
    return (
        normalized in placeholders
        or any(label in placeholders for label in labels)
        or normalized.endswith((".local", ".internal", ".invalid", ".example", ".test", ".localhost"))
    )


def _valid_public_dns_hostname(host: str) -> bool:
    try:
        ascii_host = host.encode("idna").decode("ascii").lower().rstrip(".")
    except UnicodeError:
        return False
    if _is_placeholder_or_nonpublic_hostname(ascii_host) or len(ascii_host) > 253:
        return False
    labels = ascii_host.split(".")
    return len(labels) >= 2 and all(
        label and len(label) <= 63
        and re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label)
        for label in labels
    )


def _valid_public_stream_url(value: str) -> bool:
    """Require the exact public HTTPS listener URL used by production monitors."""
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        parsed = urlsplit(value.strip())
        host = parsed.hostname
        if (
            parsed.scheme.lower() != "https" or not host
            or parsed.username is not None or parsed.password is not None
            or parsed.path != "/stream" or parsed.query or parsed.fragment
            or parsed.port not in (None, 443)
        ):
            return False
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            return _valid_public_dns_hostname(host)
        return address.is_global
    except ValueError:
        return False


def _valid_public_origin(value: str) -> bool:
    """Accept one exact browser origin without credentials, paths or unsafe hosts."""
    if not isinstance(value, str) or not value or value == "*":
        return False
    try:
        parsed = urlsplit(value)
        scheme = parsed.scheme.lower()
        host = parsed.hostname
        if (scheme not in {"http", "https"} or not host
                or parsed.username is not None or parsed.password is not None
                or parsed.path not in {"", "/"} or parsed.query or parsed.fragment):
            return False
        port = parsed.port
        if port is not None and not (
            (scheme == "https" and port == 443) or
            (scheme == "http" and port == 80)
        ):
            return False
        host = host.rstrip(".").lower()
        local = host == "localhost"
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None:
            local = address.is_loopback
            if not local and not address.is_global:
                return False
        elif not local and not _valid_public_dns_hostname(host):
            return False
        return scheme == "https" or local
    except ValueError:
        return False


def _origin_configuration_problems(values: Mapping[str, str]) -> list[str]:
    """Validate optional CORS origins using the API's exact-origin contract."""
    raw = values.get("RF983_PUBLIC_WEB_ORIGINS")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raw = values.get("RF983_CORS_ORIGIN", "")
    if not isinstance(raw, str) or not raw.strip():
        return []
    entries = [entry.strip() for entry in raw.split(",")]
    if len(entries) > 20 or any(not entry for entry in entries):
        return ["RF983_PUBLIC_WEB_ORIGINS must contain 1–20 non-empty exact origins"]
    if any(not _valid_public_origin(entry) for entry in entries):
        return ["RF983_PUBLIC_WEB_ORIGINS must contain exact HTTPS public origins (or local HTTP origins), without credentials, paths, queries, fragments, wildcards or non-standard ports"]
    canonical = []
    for entry in entries:
        parsed = urlsplit(entry)
        host = (parsed.hostname or "").encode("idna").decode("ascii").lower().rstrip(".")
        port = parsed.port
        if ":" in host:
            host = f"[{host}]"
        if port in {80, 443}:
            port = None
        canonical.append(f"{parsed.scheme.lower()}://{host}" + (f":{port}" if port else ""))
    if len(set(canonical)) != len(canonical):
        return ["RF983_PUBLIC_WEB_ORIGINS must not contain duplicate origins"]
    return []


def validate_environment(env: Mapping[str, str] | None = None, check_filesystem: bool = True) -> list[str]:
    values = os.environ if env is None else env
    problems: list[str] = []
    problems.extend(_origin_configuration_problems(values))
    public_stream_url = values.get("RF983_PUBLIC_STREAM_URL", "").strip()
    if public_stream_url and not _valid_public_stream_url(public_stream_url):
        problems.append("RF983_PUBLIC_STREAM_URL must be an exact public HTTPS URL ending in /stream, without credentials, query, fragment, placeholder host or non-standard port")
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
