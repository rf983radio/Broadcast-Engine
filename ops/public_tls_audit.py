#!/usr/bin/env python3
"""Read-only DNS and public TLS certificate audit for the RF983 public hostname."""
from __future__ import annotations

import argparse
import ipaddress
import json
import re
import socket
import ssl
import sys
from datetime import datetime, timezone
from typing import Callable


def _hostname(value: str) -> str:
    host = value.strip().rstrip(".").lower()
    if not host or "://" in host or any(ch in host for ch in "/?#@"):
        raise ValueError("hostname must be a DNS name, not a URL or address with a path")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ValueError("provide a DNS hostname, not an IP address")
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ValueError("hostname is not valid IDNA") from exc
    if len(host) > 253 or "." not in host:
        raise ValueError("hostname must be a fully qualified DNS name")
    labels = host.split(".")
    if any(not label or len(label) > 63 or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label) for label in labels):
        raise ValueError("hostname contains an invalid DNS label")
    return host


def audit_public_tls(
    hostname: str,
    *,
    port: int = 443,
    timeout: float = 5.0,
    min_validity_days: int = 21,
    resolver: Callable | None = None,
    connector: Callable | None = None,
    context_factory: Callable | None = None,
    now: datetime | None = None,
) -> dict:
    """Resolve a public hostname and verify its live TLS certificate without changing state."""
    host = _hostname(hostname)
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("port must be an integer between 1 and 65535")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= 30:
        raise ValueError("timeout must be greater than 0 and at most 30 seconds")
    if isinstance(min_validity_days, bool) or not isinstance(min_validity_days, int) or not 1 <= min_validity_days <= 365:
        raise ValueError("minimum certificate validity must be between 1 and 365 days")
    resolver = resolver or socket.getaddrinfo
    connector = connector or socket.create_connection
    context_factory = context_factory or ssl.create_default_context
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    current = current.astimezone(timezone.utc)

    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    addresses: list[str] = []
    try:
        answers = resolver(host, port, type=socket.SOCK_STREAM)
        for answer in answers:
            address = answer[4][0]
            try:
                normalized = str(ipaddress.ip_address(address))
            except ValueError:
                continue
            if normalized not in addresses:
                addresses.append(normalized)
        add("dns_resolution", bool(addresses),
            f"hostname resolved to {len(addresses)} unique address(es)" if addresses
            else "DNS returned no usable IP addresses")
    except (OSError, socket.gaierror):
        add("dns_resolution", False, "DNS resolution failed")

    if not addresses:
        for name in ("tls_connection", "certificate_trust", "hostname_validation", "certificate_expiry"):
            add(name, False, "TLS checks skipped because DNS did not resolve")
        return _report(host, port, min_validity_days, addresses, checks, current)

    try:
        context = context_factory()
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.check_hostname = True
        context.verify_mode = ssl.CERT_REQUIRED
        with connector((host, port), timeout=timeout) as raw_socket:
            with context.wrap_socket(raw_socket, server_hostname=host) as tls_socket:
                certificate = tls_socket.getpeercert()
                protocol = tls_socket.version() or "unknown"
                cipher_info = tls_socket.cipher()
        add("tls_connection", True, f"verified TLS connection negotiated {protocol}")
        add("certificate_trust", True, "certificate chain trusted by the system CA store")
        add("hostname_validation", True, "TLS hostname verification succeeded")
        expiry_text = certificate.get("notAfter")
        if not expiry_text:
            add("certificate_expiry", False, "peer certificate did not expose an expiry date")
        else:
            expiry = datetime.fromtimestamp(ssl.cert_time_to_seconds(expiry_text), timezone.utc)
            remaining = (expiry - current).total_seconds()
            days_remaining = remaining / 86400
            ok = remaining > 0 and days_remaining >= min_validity_days
            add("certificate_expiry", ok,
                f"certificate expires in {days_remaining:.1f} days; minimum required is {min_validity_days}")
    except ssl.SSLCertVerificationError:
        add("tls_connection", False, "TLS certificate verification or hostname validation failed")
        add("certificate_trust", False, "certificate chain could not be verified by the system CA store")
        add("hostname_validation", False, "TLS hostname verification failed or could not be completed")
        add("certificate_expiry", False, "certificate details unavailable after TLS verification failure")
    except (OSError, ssl.SSLError, TimeoutError, ValueError):
        add("tls_connection", False, "TLS connection failed or timed out")
        add("certificate_trust", False, "certificate trust could not be established")
        add("hostname_validation", False, "hostname validation could not be completed")
        add("certificate_expiry", False, "certificate details unavailable")
    return _report(host, port, min_validity_days, addresses, checks, current)


def _report(host: str, port: int, minimum_days: int, addresses: list[str],
            checks: list[dict], generated_at: datetime) -> dict:
    failed = sum(not item["ok"] for item in checks)
    return {
        "schema_version": 1,
        "generated_at": generated_at.isoformat(),
        "hostname": host,
        "port": port,
        "resolved_addresses": addresses,
        "minimum_certificate_validity_days": minimum_days,
        "ready": failed == 0,
        "passed": len(checks) - failed,
        "failed": failed,
        "checks": checks,
        "scope": "read-only DNS and public TLS audit; verifies DNS answers, system-CA trust, TLS hostname validation and certificate expiry; does not change DNS, certificates or firewall rules, and does not prove public audio, uptime or listener capacity",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hostname", required=True, help="public RF983 DNS hostname (not a URL)")
    parser.add_argument("--port", type=int, default=443)
    parser.add_argument("--timeout", type=float, default=5.0)
    parser.add_argument("--min-validity-days", type=int, default=21)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        report = audit_public_tls(args.hostname, port=args.port, timeout=args.timeout,
                                  min_validity_days=args.min_validity_days)
    except ValueError as exc:
        print(f"RF983 public TLS audit configuration error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for item in report["checks"]:
            print(f"[{'PASS' if item['ok'] else 'FAIL'}] {item['name']}: {item['detail']}")
        print(f"Summary: {report['passed']} passed, {report['failed']} failed")
        print(report["scope"])
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
