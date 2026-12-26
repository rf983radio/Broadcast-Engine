#!/usr/bin/env python3
"""Fail-closed preflight for the RF983 control service host configuration."""
from __future__ import annotations

import argparse
import ipaddress
import os
import re
import stat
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



def _valid_private_service_host(host: str) -> bool:
    """Accept local/private Icecast hosts, never cloud metadata destinations."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        try:
            normalized = host.encode("idna").decode("ascii").lower().rstrip(".")
        except UnicodeError:
            return False
        # Single-label service names are resolved only by the host's private
        # resolver/search domain. Metadata labels are rejected even beneath an
        # internal suffix (for example metadata.google.internal).
        if not normalized or len(normalized) > 253:
            return False
        labels = normalized.split(".")
        valid_labels = all(
            label and len(label) <= 63
            and re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label)
            for label in labels
        )
        if any(label in {"metadata", "instance-data"} for label in labels):
            return False
        private_name = (
            len(labels) == 1
            or normalized.endswith((".internal", ".local", ".lan"))
        )
        return valid_labels and private_name

    # Link-local ranges are not accepted: they include common cloud instance
    # metadata endpoints (169.254.169.254, 169.254.170.2 and IPv6 link-local
    # addresses). Also deny well-known metadata IPs outside those ranges.
    metadata_addresses = {
        ipaddress.ip_address("100.100.100.200"),  # Alibaba Cloud metadata
        ipaddress.ip_address("fd00:ec2::254"),    # AWS IMDS IPv6
    }
    if address.is_link_local or address in metadata_addresses:
        return False
    # ipaddress.is_private also includes documentation-only and other
    # special-purpose ranges. Permit only RFC1918 IPv4, IPv6 ULA and loopback.
    # Link-local and all other special-use/global ranges remain denied.
    if address.is_loopback:
        return True
    private_networks = (
        ipaddress.ip_network("10.0.0.0/8"),
        ipaddress.ip_network("172.16.0.0/12"),
        ipaddress.ip_network("192.168.0.0/16"),
        ipaddress.ip_network("fc00::/7"),
    )
    return any(
        address.version == network.version and address in network
        for network in private_networks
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
        # HTTPS origins are public-facing: loopback is never a valid production host.
        # Plain HTTP remains limited to local development origins.
        return (scheme == "https" and not local) or (scheme == "http" and local)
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


def _canonical_origin(value: str) -> str:
    parsed = urlsplit(value)
    host = (parsed.hostname or "").encode("idna").decode("ascii").lower().rstrip(".")
    if ":" in host:
        host = f"[{host}]"
    port = parsed.port
    if port in {80, 443}:
        port = None
    return f"{parsed.scheme.lower()}://{host}" + (f":{port}" if port else "")


def _production_configuration_problems(values: Mapping[str, str]) -> list[str]:
    """Require the complete public/runtime configuration for a launch host."""
    problems: list[str] = []
    origins_raw = values.get("RF983_PUBLIC_WEB_ORIGINS", "")
    if not isinstance(origins_raw, str) or not origins_raw.strip():
        problems.append("RF983_PUBLIC_WEB_ORIGINS is required for production")
        origins: list[str] = []
    else:
        origins = [item.strip() for item in origins_raw.split(",")]
        # The general origin validator permits local HTTP origins for development.
        # The production profile must contain only public HTTPS origins.
        for origin in origins:
            try:
                if urlsplit(origin).scheme.lower() != "https" or not _valid_public_origin(origin):
                    problems.append("RF983_PUBLIC_WEB_ORIGINS must contain only public HTTPS origins for production")
                    break
            except (ValueError, UnicodeError):
                problems.append("RF983_PUBLIC_WEB_ORIGINS must contain only public HTTPS origins for production")
                break

    website_url = values.get("RF983_PUBLIC_WEBSITE_URL", "")
    website_origin = ""
    if not isinstance(website_url, str) or not website_url.strip():
        problems.append("RF983_PUBLIC_WEBSITE_URL is required for production")
    else:
        try:
            parsed = urlsplit(website_url.strip())
            if (parsed.scheme.lower() != "https" or parsed.path not in {"", "/"}
                    or parsed.query or parsed.fragment or not _valid_public_origin(website_url.strip())):
                raise ValueError
            website_origin = _canonical_origin(website_url.strip())
        except (ValueError, UnicodeError):
            problems.append("RF983_PUBLIC_WEBSITE_URL must be a public HTTPS origin without credentials, non-standard ports, paths, queries or fragments")

    if origins and website_origin:
        try:
            canonical_origins = {_canonical_origin(item) for item in origins}
            if website_origin not in canonical_origins:
                problems.append("RF983_PUBLIC_WEB_ORIGINS must include the RF983_PUBLIC_WEBSITE_URL origin")
        except (ValueError, UnicodeError):
            pass

    stream_url = values.get("RF983_PUBLIC_STREAM_URL", "")
    if not isinstance(stream_url, str) or not _valid_public_stream_url(stream_url):
        problems.append("RF983_PUBLIC_STREAM_URL is required and must be a valid public HTTPS /stream URL")
    legacy_stream = values.get("STREAM_URL", "")
    if legacy_stream and isinstance(stream_url, str) and legacy_stream.strip() != stream_url.strip():
        problems.append("STREAM_URL must exactly match RF983_PUBLIC_STREAM_URL when set")

    if values.get("RF983_REQUIRE_MEDIA_RIGHTS", "").strip() != "1":
        problems.append("RF983_REQUIRE_MEDIA_RIGHTS must be 1 for production")
    if values.get("RF983_MEDIA_RIGHTS_TERRITORY", "IN").strip() != "IN":
        problems.append("RF983_MEDIA_RIGHTS_TERRITORY must be IN for the India launch")
    registry_value = values.get("RF983_MEDIA_RIGHTS_REGISTRY", "").strip()
    if not registry_value:
        problems.append("RF983_MEDIA_RIGHTS_REGISTRY is required for production")
    else:
        registry = Path(registry_value)
        if not registry.is_file() or not os.access(registry, os.R_OK):
            problems.append("RF983_MEDIA_RIGHTS_REGISTRY must be an existing readable file")
        else:
            try:
                mode = stat.S_IMODE(registry.stat().st_mode)
                if mode & 0o027:
                    problems.append("RF983_MEDIA_RIGHTS_REGISTRY must not be world-accessible or group-writable")
            except OSError:
                problems.append("RF983_MEDIA_RIGHTS_REGISTRY permissions could not be inspected")

    interface = values.get("RF983_NETWORK_INTERFACE", "").strip()
    if not interface or interface.upper().startswith(("REPLACE_", "CHANGE_", "YOUR_")):
        problems.append("RF983_NETWORK_INTERFACE must name the actual RF983 Cloud network interface")

    source = values.get("RF983_ICECAST_SOURCE_URL", "").strip()
    try:
        parsed_source = urlsplit(source)
        if (parsed_source.scheme != "icecast" or not parsed_source.hostname
                or not _valid_private_service_host(parsed_source.hostname)
                or parsed_source.port is None or not parsed_source.username
                or not parsed_source.password or not parsed_source.path.startswith("/")
                or parsed_source.query or parsed_source.fragment):
            raise ValueError
    except ValueError:
        problems.append("RF983_ICECAST_SOURCE_URL must target a private/local Icecast host with a complete source URL; its value is never displayed")

    return problems


def validate_environment(env: Mapping[str, str] | None = None, check_filesystem: bool = True,
                         production: bool = False) -> list[str]:
    values = os.environ if env is None else env
    problems: list[str] = []
    problems.extend(_origin_configuration_problems(values))
    if production:
        problems.extend(_production_configuration_problems(values))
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
    parser.add_argument("--production", action="store_true", help="require complete December 27 production configuration")
    args = parser.parse_args()
    problems = validate_environment(check_filesystem=not args.skip_filesystem, production=args.production)
    if problems:
        for problem in problems:
            print(f"FAIL: {problem}")
        return 1
    scope = "production" if args.production else "host"
    print(f"OK: RF983 {scope} configuration passed preflight; operator API remains loopback-only.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
