#!/usr/bin/env python3
"""Read-only audit of the effective Nginx configuration for RF983 public web security."""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path


def _block_end(source: str, opening: int) -> int:
    """Return the matching closing-brace offset, ignoring comments and quoted strings."""
    depth = 0
    quote = None
    escaped = False
    comment = False
    for pos in range(opening, len(source)):
        ch = source[pos]
        if comment:
            if ch == "\\n":
                comment = False
            continue
        if quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            continue
        if ch == "#":
            comment = True
        elif ch in ("'", '"'):
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return pos
    raise ValueError("unbalanced Nginx configuration block")


def _block_pattern(keyword: str) -> re.Pattern:
    if keyword == "location":
        # Unlike server, a location directive includes a modifier/path before "{".
        return re.compile(r"(?m)^\\s*location\\s+[^{};]*\\{")
    return re.compile(r"(?m)^\\s*" + re.escape(keyword) + r"\\s*\\{")


def _blocks(source: str, keyword: str) -> list[str]:
    """Extract balanced Nginx blocks while ignoring braces in strings and comments."""
    found = []
    for match in _block_pattern(keyword).finditer(source):
        opening = match.end() - 1
        closing = _block_end(source, opening)
        found.append(source[opening + 1:closing])
    return found


def _strip_location_blocks(block: str) -> str:
    """Remove complete child location blocks before checking server-level directives."""
    pieces = []
    cursor = 0
    for match in _block_pattern("location").finditer(block):
        if match.start() < cursor:
            continue
        closing = _block_end(block, match.end() - 1)
        pieces.append(block[cursor:match.start()])
        cursor = closing + 1
    pieces.append(block[cursor:])
    return "".join(pieces)


def _top_level_directive(block: str, name: str, value_pattern: str) -> bool:
    """Match a directive outside nested location blocks and comments."""
    without_locations = _strip_location_blocks(block)
    return re.search(
        r"(?m)^\\s*" + re.escape(name) + r"\\s+" + value_pattern + r"\\s*;",
        without_locations,
    ) is not None


def audit_effective_config(source: str) -> dict:
    checks = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    try:
        servers = _blocks(source, "server")
        tls_servers = [
            server for server in servers
            if re.search(r"(?m)^\\s*listen\\s+[^;]*\\b443\\b[^;]*\\bssl\\b[^;]*;", server)
        ]
        add(
            "public_tls_server",
            bool(tls_servers),
            "effective configuration contains an HTTPS server listening on TLS port 443"
            if tls_servers else "no HTTPS server listening on TLS port 443 was found",
        )
        if not tls_servers:
            return _report(checks)

        required_headers = {
            "content_security_policy": (
                r'add_header\\s+Content-Security-Policy\\s+"default-src \'self\';[^"]*"\\s+always',
                "strict same-origin Content Security Policy",
            ),
            "permissions_policy": (
                r'add_header\\s+Permissions-Policy\\s+"camera=\\(\\), microphone=\\(\\), geolocation=\\(\\), payment=\\(\\), usb=\\(\\)"\\s+always',
                "restrictive browser Permissions-Policy",
            ),
            "cross_origin_opener": (
                r"add_header\\s+Cross-Origin-Opener-Policy\\s+same-origin\\s+always",
                "same-origin opener policy",
            ),
            "cross_origin_resource": (
                r"add_header\\s+Cross-Origin-Resource-Policy\\s+same-origin\\s+always",
                "same-origin resource policy",
            ),
        }
        for name, (pattern, description) in required_headers.items():
            ok = any(
                _top_level_directive(server, "add_header", pattern.removeprefix(r"add_header\\s+"))
                for server in tls_servers
            )
            add(name, ok, description + (" is present" if ok else " is missing from the TLS server"))

        tls_text = "\\n".join(tls_servers)
        required_locations = {
            "public_stream_route": r"location\\s*=\\s*/stream\\s*\\{",
            "public_api_route": r"location\\s+\\^~\\s+/api/public/\\s*\\{",
            "private_operator_block": r"location\\s*=\\s*/operator\\s*\\{\\s*return\\s+404\\s*;",
            "private_api_block": r"location\\s+\\^~\\s+/api/v2/\\s*\\{\\s*return\\s+404\\s*;",
            "private_admin_block": r"location\\s+\\^~\\s+/admin/\\s*\\{\\s*return\\s+404\\s*;",
            "private_icecast_status_block": r"location\\s*=\\s*/status\\.xsl\\s*\\{\\s*return\\s+404\\s*;",
        }
        for name, pattern in required_locations.items():
            ok = re.search(pattern, tls_text) is not None
            add(name, ok, "required public/private route boundary is present" if ok
                else "required public/private route boundary is missing from the TLS server")

        locations = _blocks(tls_text, "location")
        overriding = [
            loc for loc in locations
            if re.search(r"(?m)(?:^|;)\\s*add_header\\s+", loc)
        ]
        add(
            "location_header_inheritance",
            not overriding,
            "no nested location overrides server-level security headers" if not overriding
            else "a nested location declares add_header and may override inherited security headers",
        )
    except ValueError:
        add("configuration_syntax", False, "effective Nginx configuration contains an unbalanced block")
    return _report(checks)


def _report(checks):
    failed = sum(not item["ok"] for item in checks)
    return {
        "schema_version": 1,
        "ok": failed == 0,
        "decision": "GO" if failed == 0 else "NO_GO",
        "summary": {"passed": len(checks) - failed, "failed": failed, "total": len(checks)},
        "checks": checks,
        "scope": "read-only static audit of nginx -T output; not a live HTTP/TLS or browser test",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config-dump", type=Path, help="saved output of nginx -T; defaults to executing nginx -T")
    args = parser.parse_args()
    try:
        if args.config_dump:
            source = args.config_dump.read_text(encoding="utf-8")
        else:
            result = subprocess.run(
                ["nginx", "-T"], check=False, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=20,
            )
            if result.returncode:
                print("NO_GO: nginx -T could not read the effective configuration", file=sys.stderr)
                return 2
            source = result.stdout
    except (OSError, subprocess.SubprocessError, UnicodeError):
        print("NO_GO: effective Nginx configuration could not be read", file=sys.stderr)
        return 2
    report = audit_effective_config(source)
    print("RF983 EFFECTIVE NGINX SECURITY: " + report["decision"])
    for item in report["checks"]:
        print(("[PASS] " if item["ok"] else "[FAIL] ") + item["name"] + ": " + item["detail"])
    print("Summary: {passed} passed, {failed} failed".format(**report["summary"]))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
