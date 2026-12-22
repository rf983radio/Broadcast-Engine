#!/usr/bin/env python3
"""Audit RF983 CLOUD host readiness without exposing credentials or claiming deployment."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "cloud" / "compose.yaml"


def parse_compose_services(output: str) -> dict[str, str]:
    """Parse Docker Compose's JSON-lines output into service -> state."""
    states: dict[str, str] = {}
    for line in output.splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        service = str(item.get("Service") or item.get("Name") or "unknown")
        state = str(item.get("State") or item.get("Status") or "unknown").lower()
        states[service] = state
    return states


def inspect_compose(docker: str = "docker") -> tuple[bool, str]:
    try:
        result = subprocess.run(
            [docker, "compose", "-f", str(COMPOSE), "ps", "--format", "json"],
            cwd=ROOT, capture_output=True, text=True, timeout=20, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False, "Docker Compose status command could not run."
    if result.returncode:
        return False, "Docker Compose could not read the project status."
    try:
        states = parse_compose_services(result.stdout)
    except (json.JSONDecodeError, TypeError):
        return False, "Docker Compose returned an unreadable status response."
    required = {"database", "redis", "nextcloud", "cron"}
    missing = sorted(required - states.keys())
    unhealthy = sorted(name for name in required & states.keys()
                       if not any(token in states[name] for token in ("running", "healthy")))
    if missing or unhealthy:
        details = []
        if missing:
            details.append("missing: " + ", ".join(missing))
        if unhealthy:
            details.append("not running/healthy: " + ", ".join(unhealthy))
        return False, "; ".join(details)
    return True, "All required Compose services report running/healthy."


def check_http(url: str, timeout: float = 8.0) -> tuple[bool, str]:
    try:
        request = Request(url, headers={"User-Agent": "RF983-Cloud-Readiness/1.0"})
        with urlopen(request, timeout=timeout) as response:
            code = response.status
            if 200 <= code < 400:
                return True, f"HTTP endpoint responded with status {code}."
            return False, f"HTTP endpoint returned status {code}."
    except (URLError, TimeoutError, OSError, ValueError):
        return False, "HTTP endpoint could not be reached."


def check_tls(hostname: str, port: int = 443, timeout: float = 5.0) -> tuple[bool, str]:
    try:
        context = ssl.create_default_context()
        with socket.create_connection((hostname, port), timeout=timeout) as raw:
            with context.wrap_socket(raw, server_hostname=hostname) as wrapped:
                cert = wrapped.getpeercert()
        expiry = ssl.cert_time_to_seconds(cert["notAfter"])
        days = int((expiry - time.time()) // 86400)
        if days < 14:
            return False, f"TLS certificate expires in {days} days; renew before launch."
        return True, f"TLS certificate is trusted and expires in {days} days."
    except (OSError, ssl.SSLError, KeyError, ValueError):
        return False, "TLS handshake or certificate validation failed."


def check_backup(path: Path, max_age_hours: float = 26.0) -> tuple[bool, str]:
    manifest = path / "SHA256SUMS"
    if not path.is_dir() or not manifest.is_file():
        return False, "Backup directory or SHA256SUMS manifest is missing."
    try:
        age = (time.time() - manifest.stat().st_mtime) / 3600
        if age < 0 or age > max_age_hours:
            return False, f"Latest backup manifest is {age:.1f} hours old."
        for line in manifest.read_text(encoding="utf-8").splitlines():
            digest, separator, filename = line.partition("  ")
            if not separator or len(digest) != 64 or not filename:
                return False, "Backup checksum manifest has an invalid entry."
            target = path / filename
            if not target.is_file():
                return False, "A file listed in the backup manifest is missing."
            import hashlib
            actual = hashlib.sha256(target.read_bytes()).hexdigest()
            if actual != digest:
                return False, "A backup checksum does not match."
        return True, f"Backup checksum verification passed; manifest age {age:.1f} hours."
    except (OSError, UnicodeError):
        return False, "Backup manifest could not be read or verified."


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-url", default="http://127.0.0.1:8088/status.php")
    parser.add_argument("--public-url", default=os.environ.get("RF983_CLOUD_PUBLIC_URL", ""))
    parser.add_argument("--backup-dir", type=Path)
    args = parser.parse_args()

    results: list[tuple[str, bool, str]] = []
    results.append(("Compose services", *inspect_compose(shutil.which("docker") or "docker")))
    results.append(("Local Nextcloud", *check_http(args.local_url)))
    if args.public_url:
        from urllib.parse import urlparse
        parsed = urlparse(args.public_url)
        if parsed.scheme != "https" or not parsed.hostname:
            results.append(("Public HTTPS", False, "Public URL must be a valid https:// URL."))
        else:
            results.append(("Public HTTPS", *check_http(args.public_url)))
            results.append(("TLS certificate", *check_tls(parsed.hostname, parsed.port or 443)))
    else:
        results.append(("Public HTTPS", False, "Not configured; public hostname is not verified."))
    if args.backup_dir:
        results.append(("Backup", *check_backup(args.backup_dir)))
    else:
        results.append(("Backup", False, "Not checked; supply --backup-dir with a protected backup set."))

    for label, passed, detail in results:
        print(f'{"PASS" if passed else "BLOCKED"}: {label}: {detail}')
    blocked = sum(not passed for _, passed, _ in results)
    print(f"\nRF983 CLOUD release gate: {len(results) - blocked}/{len(results)} checks passed.")
    print("This is a point-in-time diagnostic, not a penetration test or restore certification.")
    return 0 if blocked == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
