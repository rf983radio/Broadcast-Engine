#!/usr/bin/env python3
"""Audit RF983 CLOUD host readiness without exposing credentials or claiming deployment."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import socket
import ssl
import subprocess
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "cloud" / "compose.yaml"
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_MAX_MANIFEST_BYTES = 1024 * 1024
_HASH_CHUNK_BYTES = 1024 * 1024


def parse_compose_services(output: str) -> dict[str, dict[str, str]]:
    """Parse Docker Compose JSON-lines output, retaining health separately."""
    services: dict[str, dict[str, str]] = {}
    for line in output.splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        name = str(item.get("Service") or item.get("Name") or "unknown")
        services[name] = {
            "state": str(item.get("State") or item.get("Status") or "unknown").lower(),
            "health": str(item.get("Health") or "").lower(),
        }
    return services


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
        services = parse_compose_services(result.stdout)
    except (json.JSONDecodeError, TypeError):
        return False, "Docker Compose returned an unreadable status response."
    required = {"database", "redis", "nextcloud", "cron"}
    missing = sorted(required - services.keys())
    unhealthy = []
    for name in sorted(required & services.keys()):
        item = services[name]
        if item["state"] != "running" or item["health"] == "unhealthy":
            unhealthy.append(name)
    if missing or unhealthy:
        details = []
        if missing:
            details.append("missing: " + ", ".join(missing))
        if unhealthy:
            details.append("not running/healthy: " + ", ".join(unhealthy))
        return False, "; ".join(details)
    return True, "All required Compose services report running and no unhealthy health state."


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


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(_HASH_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check_backup(path: Path, max_age_hours: float = 26.0) -> tuple[bool, str]:
    """Verify a fresh checksum manifest without following unsafe paths or loading files into RAM."""
    try:
        root = path.resolve(strict=True)
        if not root.is_dir():
            return False, "Backup path is not a directory."
        manifest = root / "SHA256SUMS"
        if manifest.is_symlink() or not manifest.is_file():
            return False, "Backup directory or regular SHA256SUMS manifest is missing."
        if manifest.stat().st_size > _MAX_MANIFEST_BYTES:
            return False, "Backup checksum manifest exceeds the allowed size."
        age = (time.time() - manifest.stat().st_mtime) / 3600
        if age < 0 or age > max_age_hours:
            return False, f"Latest backup manifest is {age:.1f} hours old."
        entries = manifest.read_text(encoding="utf-8").splitlines()
        if not entries:
            return False, "Backup checksum manifest contains no files."
        seen: set[str] = set()
        for line in entries:
            digest, separator, filename = line.partition("  ")
            if not separator or not _SHA256_RE.fullmatch(digest) or not filename:
                return False, "Backup checksum manifest has an invalid entry."
            relative = PurePosixPath(filename)
            if relative.is_absolute() or any(part in ("", ".", "..") for part in relative.parts):
                return False, "Backup checksum manifest contains an unsafe path."
            if filename in seen:
                return False, "Backup checksum manifest contains a duplicate path."
            seen.add(filename)
            target = root.joinpath(*relative.parts)
            if target.is_symlink():
                return False, "A backup entry is a symbolic link and cannot be verified safely."
            resolved = target.resolve(strict=True)
            if not resolved.is_relative_to(root) or not resolved.is_file():
                return False, "A backup entry is missing or resolves outside the backup directory."
            if _sha256_file(resolved) != digest.lower():
                return False, "A backup checksum does not match."
        return True, f"Backup checksum verification passed for {len(entries)} file(s); manifest age {age:.1f} hours."
    except (OSError, UnicodeError, ValueError, RuntimeError):
        return False, "Backup manifest or one of its files could not be read or verified."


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
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            results.append(("Public HTTPS", False, "Public URL must be https:// and must not contain user information."))
        else:
            results.append(("Public HTTPS", *check_http(args.public_url)))
            try:
                port = parsed.port or 443
            except ValueError:
                results.append(("TLS certificate", False, "Public URL contains an invalid port."))
            else:
                results.append(("TLS certificate", *check_tls(parsed.hostname, port)))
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
