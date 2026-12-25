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
            if ch == "\n":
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


def _location_openings(source: str) -> list[tuple[int, int]]:
    """Find location directives, treating regex quantifier braces as path text."""
    found = []
    directive = re.compile(r"(?m)^[ \t]*location[ \t]+")
    quantifier = re.compile(r"\{\d+(?:,\d*)?\}")
    for match in directive.finditer(source):
        pos = match.end()
        quote = None
        escaped = False
        comment = False
        while pos < len(source):
            ch = source[pos]
            if comment:
                if ch == "\n":
                    break
                pos += 1
                continue
            if quote:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == quote:
                    quote = None
                pos += 1
                continue
            if ch == "#":
                comment = True
                pos += 1
                continue
            if ch in ("'", '"'):
                quote = ch
                pos += 1
                continue
            if ch == "\\":
                pos += 2
                continue
            if ch == "{":
                quant = quantifier.match(source, pos)
                if quant:
                    pos = quant.end()
                    continue
                found.append((match.start(), pos))
                break
            if ch == ";" or ch == "\n":
                break
            pos += 1
    return found


def _block_pattern(keyword: str) -> re.Pattern:
    return re.compile(r"(?m)^[ \t]*" + re.escape(keyword) + r"[ \t]*\{")


def _blocks(source: str, keyword: str) -> list[str]:
    """Extract balanced Nginx blocks while ignoring braces in strings and comments."""
    if keyword == "location":
        openings = _location_openings(source)
    else:
        openings = [(m.start(), m.end() - 1) for m in _block_pattern(keyword).finditer(source)]
    found = []
    for _, opening in openings:
        closing = _block_end(source, opening)
        found.append(source[opening + 1:closing])
    return found


def _strip_location_blocks(block: str) -> str:
    """Remove complete child location blocks before checking server-level directives."""
    pieces = []
    cursor = 0
    for start, opening in _location_openings(block):
        if start < cursor:
            continue
        closing = _block_end(block, opening)
        pieces.append(block[cursor:start])
        cursor = closing + 1
    pieces.append(block[cursor:])
    return "".join(pieces)


def _top_level_directive(block: str, name: str, value_pattern: str) -> bool:
    """Match a directive outside nested location blocks and comments."""
    without_locations = _strip_location_blocks(block)
    return re.search(
        r"(?m)^[ \t]*" + re.escape(name) + r"[ \t]+" + value_pattern + r"[ \t]*;",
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
            if re.search(r"(?m)^[ \t]*listen[ \t]+[^;]*\b443\b[^;]*\bssl\b[^;]*;", server)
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
                r'Content-Security-Policy[ \t]+"default-src \'self\';[^"]*"[ \t]+always',
                "strict same-origin Content Security Policy",
            ),
            "permissions_policy": (
                r'Permissions-Policy[ \t]+"camera=\(\), microphone=\(\), geolocation=\(\), payment=\(\), usb=\(\)"[ \t]+always',
                "restrictive browser Permissions-Policy",
            ),
            "cross_origin_opener": (
                r"Cross-Origin-Opener-Policy[ \t]+same-origin[ \t]+always",
                "same-origin opener policy",
            ),
            "cross_origin_resource": (
                r"Cross-Origin-Resource-Policy[ \t]+same-origin[ \t]+always",
                "same-origin resource policy",
            ),
        }
        required_locations = {
            "public_stream_route": r"location\s*=\s*/stream\s*\{",
            "public_api_route": r"location\s+\^~\s+/api/public/\s*\{",
            "private_operator_block": r"location\s*=\s*/operator\s*\{\s*return\s+404\s*;",
            "private_api_block": r"location\s+\^~\s+/api/v2/\s*\{\s*return\s+404\s*;",
            "private_admin_block": r"location\s+\^~\s+/admin/\s*\{\s*return\s+404\s*;",
            "private_icecast_status_block": r"location\s*=\s*/status\.xsl\s*\{\s*return\s+404\s*;",
        }

        def has_all_security_requirements(server: str) -> bool:
            headers_ok = all(
                _top_level_directive(server, "add_header", pattern)
                for pattern, _ in required_headers.values()
            )
            routes_ok = all(re.search(pattern, server) is not None
                            for pattern in required_locations.values())
            return headers_ok and routes_ok

        # A single TLS virtual server must contain the complete policy. Do not
        # combine headers from one server with route protections from another.
        complete_servers = [server for server in tls_servers
                            if has_all_security_requirements(server)]
        complete_policy = bool(complete_servers)
        for name, (_, description) in required_headers.items():
            add(name, complete_policy,
                description + (" is present with all required routes in one TLS server"
                               if complete_policy else
                               " is not part of one complete TLS-server security policy"))
        for name in required_locations:
            add(name, complete_policy,
                "required route boundary is present with all security headers in one TLS server"
                if complete_policy else
                "required route boundary is not part of one complete TLS-server security policy")

        locations = [loc for server in tls_servers for loc in _blocks(server, "location")]
        overriding = [
            loc for loc in locations
            if re.search(r"(?m)(?:^|;)\s*add_header\s+", loc)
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
