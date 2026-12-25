#!/usr/bin/env python3
"""Read-only audit of the local Icecast configuration used by RF983 RADIO."""
from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote, urlsplit

DEFAULT_CONFIG = "/etc/icecast2/icecast.xml"
DEFAULT_MOUNT = "/rf983.mp3"
DEFAULT_PORT = 8000
CONTROL_PORT = 8783
_WEAK_SECRETS = {"hackme", "password", "changeme", "replace-me", "your-password"}


def audit_icecast_config(
    config_path: str | Path = DEFAULT_CONFIG,
    *,
    source_url: str | None = None,
    expected_mount: str = DEFAULT_MOUNT,
    expected_port: int = DEFAULT_PORT,
) -> dict:
    """Validate local Icecast settings without returning configuration values."""
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    path = Path(config_path)
    try:
        is_symlink = path.is_symlink()
        metadata = path.stat()
        regular = stat.S_ISREG(metadata.st_mode) and not is_symlink
        permissions_ok = regular and not (stat.S_IMODE(metadata.st_mode) & 0o027)
        add("config_is_regular_file", regular, "Icecast config is a regular, non-symlink file"
            if regular else "Icecast config must be a regular, non-symlink file")
        add("config_permissions", permissions_ok,
            "config is not group-writable or world-accessible"
            if permissions_ok else "config must not be group-writable or world-accessible")
        if not regular:
            raise OSError("invalid config file")
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError, UnicodeError):
        add("config_readable_xml", False, "Icecast config is missing, unreadable or invalid XML")
        return _report(checks)
    add("config_readable_xml", root.tag == "icecast",
        "valid Icecast XML root found" if root.tag == "icecast"
        else "XML root element must be icecast")
    if root.tag != "icecast":
        return _report(checks)

    hostname = (root.findtext("hostname") or "").strip()
    hostname_ok = bool(hostname) and hostname.lower() not in {
        "localhost", "example.com", "your-hostname", "changeme"
    }
    add("hostname_configured", hostname_ok,
        "Icecast hostname is configured" if hostname_ok
        else "replace the empty or placeholder Icecast hostname")

    auth = root.find("authentication")
    source_password = (auth.findtext("source-password") or "").strip() if auth is not None else ""
    admin_password = (auth.findtext("admin-password") or "").strip() if auth is not None else ""

    def strong_secret(value: str) -> bool:
        return len(value) >= 24 and value.lower() not in _WEAK_SECRETS and not any(c.isspace() for c in value)

    source_ok = strong_secret(source_password)
    admin_ok = strong_secret(admin_password)
    add("source_password_strength", source_ok,
        "source password meets the local minimum policy" if source_ok
        else "source password must be unique, non-placeholder and at least 24 characters")
    add("admin_password_strength", admin_ok,
        "admin password meets the local minimum policy" if admin_ok
        else "admin password must be unique, non-placeholder and at least 24 characters")
    distinct = bool(source_password and admin_password and source_password != admin_password)
    add("source_admin_passwords_distinct", distinct,
        "source and admin passwords are different" if distinct
        else "source and admin passwords must be different")

    sockets = root.findall("listen-socket")
    ports: list[int] = []
    invalid_ports = False
    for socket in sockets:
        raw_port = (socket.findtext("port") or "").strip()
        try:
            port = int(raw_port)
            if not 1 <= port <= 65535:
                raise ValueError
            ports.append(port)
        except ValueError:
            invalid_ports = True
    add("listener_port_configured", not invalid_ports and expected_port in ports,
        f"an Icecast listener socket is configured on the required port {expected_port}"
        if not invalid_ports and expected_port in ports
        else f"configure a valid Icecast listener socket on port {expected_port}")
    control_exposed = CONTROL_PORT in ports
    add("control_api_port_not_used", not control_exposed,
        "Icecast does not claim the RF983 control API port"
        if not control_exposed else "Icecast must not listen on the RF983 control API port")

    mounts = [
        node for node in root.findall("mount")
        if (node.findtext("mount-name") or "").strip() == expected_mount
    ]
    mount_ok = len(mounts) == 1
    add("radio_mount_configured", mount_ok,
        f"exactly one {expected_mount} mount is configured"
        if mount_ok else f"configure exactly one {expected_mount} mount")
    public_ok = mount_ok and (mounts[0].findtext("public") or "").strip() == "1"
    add("radio_mount_public", public_ok,
        "the RF983 listener mount is explicitly public"
        if public_ok else "set public=1 on the RF983 listener mount")

    if source_url:
        try:
            parsed = urlsplit(source_url)
            parsed_port = parsed.port
            parsed_host = parsed.hostname
        except ValueError:
            parsed = None
            parsed_port = None
            parsed_host = None
        source_shape_ok = bool(
            parsed is not None
            and parsed.scheme == "icecast"
            and parsed_host
            and parsed_port == expected_port
            and parsed.path == expected_mount
            and parsed.username == "source"
            and parsed.password
        )
        add("publisher_url_matches_mount", source_shape_ok,
            "publisher URL uses the expected local Icecast port and mount"
            if source_shape_ok else "publisher URL must use icecast://, the configured listener port and exact mount")
        password_matches = (
            source_shape_ok and bool(source_password)
            and unquote(parsed.password or "") == source_password
        )
        add("publisher_password_matches_config", password_matches,
            "publisher and Icecast source passwords match"
            if password_matches else "publisher source password does not match the Icecast configuration")
    else:
        add("publisher_url_present", False,
            "RF983_ICECAST_SOURCE_URL is required to compare publisher and Icecast settings")

    return _report(checks)


def _report(checks: list[dict]) -> dict:
    failed = sum(1 for item in checks if not item["ok"])
    return {
        "schema_version": 1,
        "ready": failed == 0,
        "passed": len(checks) - failed,
        "failed": failed,
        "checks": checks,
        "scope": (
            "read-only local Icecast XML and publisher-setting audit; does not "
            "change configuration, start services, open ports, test public routing "
            "or decode listener audio"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=DEFAULT_CONFIG)
    parser.add_argument("--mount", default=DEFAULT_MOUNT)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = audit_icecast_config(
        args.config, source_url=os.environ.get("RF983_ICECAST_SOURCE_URL"),
        expected_mount=args.mount, expected_port=args.port,
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for item in report["checks"]:
            print(f"[{'PASS' if item['ok'] else 'FAIL'}] {item['name']}: {item['detail']}")
        print(f"Summary: {report['passed']} passed, {report['failed']} failed")
        print(report["scope"])
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
