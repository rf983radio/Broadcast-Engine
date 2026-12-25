#!/usr/bin/env python3
"""Audit RF983 CLOUD host readiness without exposing credentials or claiming deployment."""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import time
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[2]
import sys
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from cloud.ops.restore_rehearsal import BackupError, _sha256, inspect_archive, verify_backup

COMPOSE = ROOT / "cloud" / "compose.yaml"
ENV_FILE = ROOT / "cloud" / ".env"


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


def inspect_compose(docker: str = "docker", env_file: Path = ENV_FILE) -> tuple[bool, str]:
    """Inspect the deployed Compose project using the same protected env file as deployment."""
    if not env_file.is_file() or env_file.is_symlink():
        return False, "Cloud environment file is missing or is not a regular file."
    try:
        result = subprocess.run(
            [docker, "compose", "--env-file", str(env_file), "-f", str(COMPOSE), "ps", "--format", "json"],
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


class _NoHttpsDowngradeRedirectHandler(HTTPRedirectHandler):
    """Permit redirects except any transition from HTTPS to plaintext HTTP."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if (urlsplit(req.full_url).scheme.lower() == "https"
                and urlsplit(newurl).scheme.lower() != "https"):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def check_http(url: str, timeout: float = 8.0) -> tuple[bool, str]:
    try:
        request = Request(url, headers={"User-Agent": "RF983-Cloud-Readiness/1.0"})
        opener = build_opener(_NoHttpsDowngradeRedirectHandler())
        with opener.open(request, timeout=timeout) as response:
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
    """Verify backup checksums and archive safety; this does not certify application restore."""
    try:
        verified = verify_backup(path, max_age_hours=max_age_hours)
        _, unpacked_bytes, member_count = inspect_archive(verified["archive"])
        return True, (
            "Backup checksums and archive safety passed; "
            f"{member_count} archive entries, {unpacked_bytes} uncompressed bytes, "
            f"manifest age {verified['manifest_age_hours']:.1f} hours. "
            "Full isolated application restore is still required."
        )
    except (BackupError, OSError, ValueError, RuntimeError):
        return False, "Backup checksum, freshness, permissions or archive safety verification failed."


RESTORE_EVIDENCE_CHECKS = {
    "isolated_instance", "database_import", "nextcloud_start", "health_check",
    "file_read", "file_write", "user_access", "version_match", "production_untouched",
}
RESTORE_EVIDENCE_FIELDS = {
    "schema_version", "generated_at", "test_instance", "backup_manifest_sha256", "checks",
}
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
MAX_RESTORE_EVIDENCE_BYTES = 64 * 1024


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


def check_restore_evidence(evidence_path: Path, backup_dir: Path,
                           max_age_hours: float = 26.0) -> tuple[bool, str]:
    """Require fresh, private, backup-matched evidence of a real isolated app restore."""
    try:
        if not math.isfinite(max_age_hours) or max_age_hours <= 0:
            raise ValueError("invalid evidence age policy")
        verified = verify_backup(backup_dir, max_age_hours=max_age_hours)
        info = evidence_path.lstat()
        if (not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode)
                or info.st_nlink != 1 or info.st_mode & 0o077
                or (hasattr(os, "geteuid") and info.st_uid != os.geteuid())):
            raise ValueError("evidence must be a private single-link regular file")
        if info.st_size <= 0 or info.st_size > MAX_RESTORE_EVIDENCE_BYTES:
            raise ValueError("evidence file is empty or too large")
        descriptor = os.open(evidence_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            opened = os.fstat(descriptor)
            if (not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1
                    or opened.st_mode & 0o077 or opened.st_size != info.st_size
                    or opened.st_dev != info.st_dev or opened.st_ino != info.st_ino
                    or (hasattr(os, "geteuid") and opened.st_uid != os.geteuid())):
                raise ValueError("evidence changed during validation")
            with os.fdopen(descriptor, "r", encoding="utf-8") as stream:
                descriptor = -1
                report = json.load(stream, object_pairs_hook=_unique_json_object)
        finally:
            if descriptor >= 0:
                os.close(descriptor)

        if not isinstance(report, dict) or set(report) != RESTORE_EVIDENCE_FIELDS:
            raise ValueError("evidence has missing or unknown top-level fields")
        if type(report["schema_version"]) is not int or report["schema_version"] != 1:
            raise ValueError("evidence schema version is invalid")
        instance = report["test_instance"]
        if (not isinstance(instance, str) or not instance.strip()
                or len(instance) > 128
                or any(ord(char) < 32 or ord(char) == 127 for char in instance)):
            raise ValueError("isolated test instance identity is invalid")
        generated = report["generated_at"]
        if not isinstance(generated, str):
            raise ValueError("evidence timestamp is invalid")
        timestamp = datetime.fromisoformat(
            generated[:-1] + "+00:00" if generated.endswith("Z") else generated
        )
        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise ValueError("evidence timestamp must include a timezone")
        age_seconds = (datetime.now(timezone.utc) - timestamp.astimezone(timezone.utc)).total_seconds()
        if age_seconds < -300 or age_seconds > max_age_hours * 3600:
            raise ValueError("evidence is outside the permitted freshness window")
        digest = report["backup_manifest_sha256"]
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            raise ValueError("backup manifest identity is invalid")
        actual_digest = _sha256(Path(verified["backup_dir"]) / "SHA256SUMS")
        if digest != actual_digest:
            raise ValueError("restore evidence refers to a different backup")
        checks = report["checks"]
        if not isinstance(checks, dict) or set(checks) != RESTORE_EVIDENCE_CHECKS:
            raise ValueError("restore evidence check set is incomplete or contains unknown checks")
        if any(value is not True for value in checks.values()):
            raise ValueError("one or more isolated restore checks did not pass")
        return True, (
            "Fresh isolated application-restore evidence passed and matches the verified backup; "
            "database import, application health, file access, version match and production isolation were attested."
        )
    except (BackupError, OSError, UnicodeError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        return False, "Restore evidence is missing, stale, malformed, unsafe or does not match the verified backup."


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-url", default="http://127.0.0.1:8088/status.php")
    parser.add_argument("--public-url", default=os.environ.get("RF983_CLOUD_PUBLIC_URL", ""))
    parser.add_argument("--backup-dir", type=Path)
    parser.add_argument("--restore-evidence", type=Path,
                        help="private JSON evidence from a completed isolated Nextcloud application restore")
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
    if args.restore_evidence and args.backup_dir:
        results.append(("Isolated application restore", *check_restore_evidence(
            args.restore_evidence, args.backup_dir
        )))
    else:
        results.append(("Isolated application restore", False,
                        "Not verified; supply both --backup-dir and --restore-evidence after a real isolated application restore."))

    for label, passed, detail in results:
        print(f'{"PASS" if passed else "BLOCKED"}: {label}: {detail}')
    blocked = sum(not passed for _, passed, _ in results)
    print(f"\nRF983 CLOUD release gate: {len(results) - blocked}/{len(results)} checks passed.")
    print("This is a point-in-time diagnostic, not a penetration test or restore certification.")
    return 0 if blocked == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
