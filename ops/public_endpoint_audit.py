#!/usr/bin/env python3
"""Fail-closed audit of RF983's public HTTPS listener and website origins.

This validates configuration syntax and policy only. It does not resolve DNS,
open network connections, validate TLS certificates, or prove a stream is live.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import sys
from typing import Mapping
from urllib.parse import urlsplit

_PLACEHOLDER_SUFFIXES = (".example", ".invalid", ".test", ".localhost")
_PLACEHOLDER_NAMES = {"example.com", "example.org", "example.net"}
_HOST_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def _public_hostname(host: str) -> tuple[bool, str]:
    value = host.rstrip(".").lower()
    if not value or value == "localhost" or value.endswith(_PLACEHOLDER_SUFFIXES):
        return False, "hostname is empty, local-only or a reserved placeholder"
    if value in _PLACEHOLDER_NAMES:
        return False, "hostname is a reserved example domain"
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        labels = value.split(".")
        if len(labels) < 2 or any(not _HOST_LABEL.fullmatch(label) for label in labels):
            return False, "hostname is not a valid fully-qualified DNS name"
        return True, "hostname has valid public-DNS syntax (DNS resolution not tested)"
    if not address.is_global:
        return False, "IP address is not globally routable"
    return True, "IP address is globally routable (reachability not tested)"


def _parse_public_https_url(value: str, *, expected_path: str | None = None) -> tuple[bool, str, str | None]:
    try:
        parsed = urlsplit(value.strip())
        if parsed.scheme.lower() != "https":
            return False, "URL must use HTTPS", None
        if parsed.username is not None or parsed.password is not None:
            return False, "URL must not contain embedded credentials", None
        if parsed.query or parsed.fragment:
            return False, "URL must not contain a query string or fragment", None
        if not parsed.hostname:
            return False, "URL must include a hostname", None
        try:
            port = parsed.port
        except ValueError:
            return False, "URL contains an invalid port", None
        if port not in (None, 443):
            return False, "public endpoint must use standard HTTPS port 443", None
        ok, detail = _public_hostname(parsed.hostname)
        if not ok:
            return False, detail, None
        if expected_path is not None and parsed.path != expected_path:
            return False, f"public listener path must be exactly {expected_path}", None
        if expected_path is None and parsed.path not in ("", "/"):
            return False, "website origins must not include a path", None
        host_text = parsed.hostname.lower()
        if ":" in host_text:
            host_text = f"[{host_text}]"
        origin = f"https://{host_text}"
        return True, detail, origin
    except (TypeError, ValueError):
        return False, "URL could not be parsed", None


def audit_public_endpoints(env: Mapping[str, str] | None = None) -> dict:
    values = os.environ if env is None else env
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    stream = values.get("RF983_PUBLIC_STREAM_URL", "").strip()
    stream_ok, stream_detail, stream_origin = _parse_public_https_url(
        stream, expected_path="/stream"
    )
    add("public_stream_url", stream_ok,
        stream_detail if stream_ok else (
            "RF983_PUBLIC_STREAM_URL is missing" if not stream else stream_detail
        ))

    api_base = values.get("RF983_PUBLIC_API_BASE_URL", "").strip()
    api_ok, api_detail, api_origin = _parse_public_https_url(api_base)
    add("public_api_base_url", api_ok,
        api_detail if api_ok else (
            "RF983_PUBLIC_API_BASE_URL is missing" if not api_base else api_detail
        ))

    raw_origins = values.get("RF983_PUBLIC_WEB_ORIGINS", "").strip()
    origins = [item.strip() for item in raw_origins.split(",") if item.strip()]
    origin_values: list[str] = []
    origin_errors: list[str] = []
    for origin in origins:
        ok, detail, parsed_origin = _parse_public_https_url(origin)
        if not ok:
            origin_errors.append(detail)
        elif parsed_origin not in origin_values:
            origin_values.append(parsed_origin)

    origins_ok = bool(origins) and not origin_errors
    add("public_web_origins", origins_ok,
        "all website origins use valid public HTTPS origins"
        if origins_ok else (
            "; ".join(origin_errors) if origin_errors
            else "RF983_PUBLIC_WEB_ORIGINS must contain at least one explicit HTTPS origin"
        ))

    allowlist_ok = bool(stream_origin and stream_origin in origin_values)
    add("stream_origin_allowlisted", allowlist_ok,
        "listener hostname is included in the explicit public-origin allowlist"
        if allowlist_ok else
        "listener hostname must exactly match one RF983_PUBLIC_WEB_ORIGINS origin")

    api_allowlisted = bool(api_origin and api_origin in origin_values)
    add("api_origin_allowlisted", api_allowlisted,
        "public API hostname is included in the explicit public-origin allowlist"
        if api_allowlisted else
        "public API hostname must exactly match one RF983_PUBLIC_WEB_ORIGINS origin")

    failed = sum(not item["ok"] for item in checks)
    return {
        "ready": failed == 0,
        "failed": failed,
        "checks": checks,
        "scope": (
            "configuration policy only; DNS, TLS certificate validity, HTTP reachability, "
            "audio decoding, uptime and hosting ownership are not tested"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    args = parser.parse_args()
    report = audit_public_endpoints()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for item in report["checks"]:
            print(f"[{'PASS' if item['ok'] else 'FAIL'}] {item['name']}: {item['detail']}")
        print(f"Summary: {report['failed']} failed check(s)")
        print(report["scope"])
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
