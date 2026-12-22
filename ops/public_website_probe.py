#!/usr/bin/env python3
"""Probe the real public RF983 website over HTTPS without exposing its URL."""
from __future__ import annotations

import argparse
import ipaddress
import json
import re
import socket
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlsplit

MAX_BODY_BYTES = 1024 * 1024
_TIMEOUT_SECONDS = 12
_PLACEHOLDERS = {"example.com", "example.org", "example.net", "localhost", "invalid", "test"}


class _HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed_host: str):
        super().__init__()
        self.allowed_host = allowed_host.rstrip(".").lower()

    def redirect_request(self, request, response, code, message, headers, new_url):
        try:
            parsed = urlsplit(new_url)
            port = parsed.port
        except ValueError as exc:
            raise ValueError("website redirect has an invalid destination") from exc
        host = (parsed.hostname or "").rstrip(".").lower()
        if (parsed.scheme != "https" or host != self.allowed_host
                or parsed.username or parsed.password or parsed.query or parsed.fragment
                or port not in (None, 443)):
            raise ValueError("website redirect left the approved HTTPS origin")
        return super().redirect_request(request, response, code, message, headers, new_url)


def _require_public_dns(host: str, port: int, resolver=socket.getaddrinfo) -> None:
    """Reject hostnames with missing, malformed, or non-public DNS answers."""
    try:
        records = resolver(host, port, type=socket.SOCK_STREAM)
        addresses = {
            ipaddress.ip_address(record[4][0])
            for record in records
        }
    except (OSError, IndexError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("public website hostname did not resolve to valid public addresses") from exc
    if not addresses or any(not address.is_global for address in addresses):
        raise ValueError("public website hostname must resolve only to globally routable addresses")


def _validate_url(value: str, *, resolver=socket.getaddrinfo):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("public website URL is missing")
    parsed = urlsplit(value.strip())
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("public website URL must be an absolute HTTPS URL")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("public website URL must not contain credentials, query strings or fragments")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("public website URL has an invalid port") from exc
    if port not in (None, 443):
        raise ValueError("public website URL must use standard HTTPS port 443")
    host = parsed.hostname.rstrip(".").lower()
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None:
        if not address.is_global:
            raise ValueError("public website URL must not use a private or non-global IP address")
    else:
        if host in _PLACEHOLDERS or host.endswith((".local", ".internal", ".invalid", ".example", ".test", ".localhost")):
            raise ValueError("public website URL uses a placeholder or non-public hostname")
        _require_public_dns(host, port or 443, resolver)
    return value.strip()


def _open_https(url: str, timeout: int):
    host = urlsplit(url).hostname or ""
    opener = urllib.request.build_opener(_HttpsOnlyRedirect(host))
    request = urllib.request.Request(url, headers={
        "User-Agent": "RF983-Launch-Probe/1.0",
        "Accept": "text/html",
        "Cache-Control": "no-cache",
    })
    return opener.open(request, timeout=timeout)


def probe_website(url: str, *, timeout: int = _TIMEOUT_SECONDS, opener=_open_https,
                  resolver=socket.getaddrinfo) -> dict:
    """Require a successful HTTPS response containing a bounded HTML document."""
    checks = []

    def add(name, ok, detail):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    try:
        safe_url = _validate_url(url, resolver=resolver)
        add("https_url_configuration", True, "public website URL is HTTPS and contains no embedded credentials")
        add("public_dns_addresses", True, "website hostname resolves only to globally routable addresses")
    except ValueError as exc:
        add("https_url_configuration", False, str(exc))
        return _report(checks)

    try:
        response = opener(safe_url, timeout)
        try:
            status = int(getattr(response, "status", response.getcode()))
            final_url = response.geturl()
            content_type = response.headers.get("Content-Type", "")
            body = response.read(MAX_BODY_BYTES + 1)
        finally:
            response.close()
        try:
            final_ok = _validate_url(final_url, resolver=resolver) is not None and (
                (urlsplit(final_url).hostname or "").rstrip(".").lower()
                == (urlsplit(safe_url).hostname or "").rstrip(".").lower()
            )
        except ValueError:
            final_ok = False
        add("https_redirect_integrity", final_ok,
            "final response remained on the approved HTTPS origin" if final_ok
            else "website redirected outside the approved HTTPS origin")
        status_ok = 200 <= status < 300
        add("public_website_http_status", status_ok,
            "public website returned a successful HTTP response" if status_ok
            else "public website did not return a successful HTTP response")
        type_ok = content_type.split(";", 1)[0].strip().lower() in {"text/html", "application/xhtml+xml"}
        add("public_website_content_type", type_ok,
            "public website returned an HTML document" if type_ok
            else "public website response is not HTML")
        size_ok = len(body) <= MAX_BODY_BYTES
        add("public_website_response_size", size_ok,
            "HTML response stayed within the 1 MiB probe limit" if size_ok
            else "HTML response exceeded the 1 MiB probe limit")
        html_ok = size_ok and bool(re.search(rb"<\\s*(?:!doctype\\s+html|html)\\b", body, re.I))
        add("public_website_document", html_ok,
            "response contains an HTML document" if html_ok
            else "response body is empty, oversized or does not contain an HTML document")
    except Exception as exc:
        # Never echo URLs, response bodies, headers or exception messages.
        add("public_website_reachable", False,
            "HTTPS request failed (" + type(exc).__name__ + ")")
    return _report(checks)


def _report(checks):
    failed = sum(not item["ok"] for item in checks)
    return {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ok": failed == 0,
        "decision": "GO" if failed == 0 else "NO_GO",
        "summary": {"passed": len(checks) - failed, "failed": failed, "total": len(checks)},
        "checks": checks,
        "scope": "point-in-time HTTPS website reachability and HTML response probe; not an uptime or browser-rendering guarantee",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=None, help="public website URL; defaults to RF983_PUBLIC_WEBSITE_URL")
    parser.add_argument("--timeout", type=int, default=_TIMEOUT_SECONDS)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.timeout <= 60:
        parser.error("--timeout must be from 1 to 60 seconds")
    import os
    report = probe_website(args.url if args.url is not None else os.environ.get("RF983_PUBLIC_WEBSITE_URL", ""),
                           timeout=args.timeout)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("RF983 PUBLIC WEBSITE: " + report["decision"])
        for check in report["checks"]:
            print(("[PASS] " if check["ok"] else "[FAIL] ") + check["name"] + ": " + check["detail"])
        print("Summary: {passed} passed, {failed} failed".format(**report["summary"]))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
