#!/usr/bin/env python3
"""Fail-closed readiness check for an RF983 host-owned Linux radio stack."""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit
from typing import Callable, Mapping


def _check(name: str, ok: bool, detail: str) -> dict:
    return {"name": name, "ok": bool(ok), "detail": detail}


def _private_icecast_url(value: str) -> bool:
    """Accept only a credentialed Icecast source on loopback/private/local LAN."""
    try:
        parsed = urlsplit(value)
        if parsed.scheme != "icecast" or not parsed.username or not parsed.password:
            return False
        if not parsed.hostname or not parsed.port or not parsed.path.startswith("/"):
            return False
        if parsed.query or parsed.fragment:
            return False
        host = parsed.hostname.rstrip(".").lower()
        if host == "localhost" or host.endswith(".local"):
            return True
        address = ipaddress.ip_address(host)
        return address.is_loopback or address.is_private or address.is_link_local
    except (ValueError, TypeError):
        return False


def run_preflight(
    env: Mapping[str, str] | None = None,
    *,
    which: Callable[[str], str | None] = shutil.which,
    run: Callable = subprocess.run,
    python_version: tuple[int, int] | None = None,
    is_dir: Callable[[str | Path], bool] = Path.is_dir,
    access: Callable[[str | Path, int], bool] = os.access,
    disk_usage: Callable[[str | Path], object] = shutil.disk_usage,
    inode_usage: Callable[[str | Path], object] = os.statvfs,
) -> dict:
    values = os.environ if env is None else env
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append(_check(name, ok, detail))

    version = python_version or sys.version_info[:2]
    add("python", version >= (3, 10),
        f"Python {version[0]}.{version[1]} (3.10+ required)")

    binaries = {}
    for name in ("ffmpeg", "ffprobe", "systemctl", "timedatectl", "icecast2"):
        binaries[name] = which(name)
        add(f"binary_{name}", bool(binaries[name]),
            f"{name} is installed" if binaries[name] else f"{name} is not installed")

    encoder_ok = False
    if binaries["ffmpeg"]:
        try:
            result = run([binaries["ffmpeg"], "-hide_banner", "-encoders"],
                         capture_output=True, text=True, timeout=10, check=False)
            output = (result.stdout or "") + (result.stderr or "")
            encoder_ok = result.returncode == 0 and "libmp3lame" in output
        except (OSError, subprocess.SubprocessError):
            encoder_ok = False
    add("ffmpeg_mp3_encoder", encoder_ok,
        "FFmpeg libmp3lame encoder is available" if encoder_ok
        else "FFmpeg libmp3lame encoder could not be confirmed")

    host = values.get("RF983_HOST", "127.0.0.1").strip()
    try:
        bind_ok = host.lower() == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        bind_ok = False
    add("private_control_bind", bind_ok,
        "control API is bound to loopback only" if bind_ok
        else "RF983_HOST must be localhost or a loopback IP")

    token = values.get("RF983_OPERATOR_TOKEN", "").strip()
    token_ok = len(token) >= 32 and not token.upper().startswith("REPLACE_")
    add("operator_secret", token_ok,
        "operator token has an acceptable length" if token_ok
        else "RF983_OPERATOR_TOKEN must be a generated secret of at least 32 characters")

    source = values.get("RF983_ICECAST_SOURCE_URL", "").strip()
    source_ok = _private_icecast_url(source)
    add("self_hosted_icecast_source", source_ok,
        "source points to a credentialed private/local Icecast endpoint (credentials hidden)"
        if source_ok else
        "RF983_ICECAST_SOURCE_URL must target your own loopback/private/local Icecast server")

    playlist = values.get("RF983_DEFAULT_PLAYLIST_ID", "").strip()
    add("default_playlist", bool(playlist),
        "default playlist is configured" if playlist else "RF983_DEFAULT_PLAYLIST_ID is missing")

    data_dir = Path(values.get("RF983_DATA_DIR", "/var/lib/rf983"))
    media_dir = Path(values.get("RF983_MEDIA_ROOT", str(data_dir / "media")))
    database = Path(values.get("RF983_AUTOMATION_DB", str(data_dir / "automation.sqlite3")))
    backup_dir = Path(values.get("RF983_BACKUP_DIR", "/var/backups/rf983"))
    media_backup_dir = Path(values.get("RF983_MEDIA_BACKUP_DIR", str(backup_dir / "media")))
    for name, path in (("data_directory", data_dir), ("media_directory", media_dir),
                       ("database_parent", database.parent), ("backup_directory", backup_dir),
                       ("media_backup_directory", media_backup_dir)):
        try:
            ready = is_dir(path) and access(path, os.R_OK | os.W_OK | os.X_OK)
        except OSError:
            ready = False
        add(name, ready, f"{name.replace('_', ' ')} exists and is accessible"
            if ready else f"{path} must exist and be accessible to the RF983 service account")

    # Persistent radio state and media need headroom for SQLite writes, logs,
    # backups and incoming media. Check every destination independently: data
    # and backup paths may be mounted on different filesystems.
    raw_minimum = values.get("RF983_MIN_FREE_BYTES", str(1024 ** 3)).strip()
    try:
        minimum_free = int(raw_minimum)
        minimum_valid = minimum_free > 0
    except (TypeError, ValueError):
        minimum_free = 0
        minimum_valid = False
    add("minimum_free_space_config", minimum_valid,
        f"minimum free-space threshold is {minimum_free} bytes" if minimum_valid
        else "RF983_MIN_FREE_BYTES must be a positive integer")
    if minimum_valid:
        for name, path in (("data_free_space", data_dir), ("media_free_space", media_dir),
                           ("backup_free_space", backup_dir),
                           ("media_backup_free_space", media_backup_dir)):
            try:
                free_bytes = int(disk_usage(path).free)
                enough = free_bytes >= minimum_free
                detail = (f"{free_bytes} bytes free (minimum {minimum_free})"
                          if enough else
                          f"only {free_bytes} bytes free; minimum is {minimum_free}")
            except (OSError, AttributeError, TypeError, ValueError):
                enough = False
                detail = "filesystem free space could not be determined"
            add(name, enough, detail)

    raw_minimum_inodes = values.get("RF983_MIN_FREE_INODES", "4096").strip()
    try:
        minimum_inodes = int(raw_minimum_inodes)
        minimum_inodes_valid = minimum_inodes > 0
    except (TypeError, ValueError):
        minimum_inodes = 0
        minimum_inodes_valid = False
    add("minimum_free_inodes_config", minimum_inodes_valid,
        f"minimum free-inode threshold is {minimum_inodes}" if minimum_inodes_valid
        else "RF983_MIN_FREE_INODES must be a positive integer")
    if minimum_inodes_valid:
        for name, path in (("data_free_inodes", data_dir), ("media_free_inodes", media_dir),
                           ("backup_free_inodes", backup_dir),
                           ("media_backup_free_inodes", media_backup_dir)):
            try:
                stats = inode_usage(path)
                # f_ffree can include inodes reserved from unprivileged
                # service accounts. Never substitute it for f_favail: the
                # launch gate must measure capacity actually available to RF983.
                available_inodes = getattr(stats, "f_favail", None)
                if available_inodes is None:
                    raise ValueError("filesystem does not report unprivileged free inodes")
                available_inodes = int(available_inodes)
                enough = available_inodes >= minimum_inodes
                detail = (f"{available_inodes} free inodes (minimum {minimum_inodes})"
                          if enough else
                          f"only {available_inodes} free inodes; minimum is {minimum_inodes}")
            except (OSError, AttributeError, TypeError, ValueError):
                enough = False
                detail = "filesystem free inode capacity could not be determined"
            add(name, enough, detail)

    if binaries["systemctl"]:
        try:
            service = run([binaries["systemctl"], "is-active", "--quiet", "icecast2"],
                          capture_output=True, text=True, timeout=5, check=False)
            active = service.returncode == 0
        except (OSError, subprocess.SubprocessError):
            active = False
    else:
        active = False
    add("icecast_service", active,
        "host-owned Icecast service is active" if active
        else "icecast2 system service is not active")

    if binaries["systemctl"]:
        try:
            enabled_result = run(
                [binaries["systemctl"], "is-enabled", "--quiet", "icecast2"],
                capture_output=True, text=True, timeout=5, check=False,
            )
            enabled = enabled_result.returncode == 0
        except (OSError, subprocess.SubprocessError):
            enabled = False
    else:
        enabled = False
    add("icecast_service_enabled", enabled,
        "host-owned Icecast service is enabled for boot" if enabled
        else "icecast2 system service is not enabled for boot")

    clock_synced = False
    if binaries["timedatectl"]:
        try:
            clock_result = run(
                [binaries["timedatectl"], "show", "--property=NTPSynchronized", "--value"],
                capture_output=True, text=True, timeout=5, check=False,
            )
            clock_synced = (
                clock_result.returncode == 0
                and (clock_result.stdout or "").strip().lower() == "yes"
            )
        except (OSError, subprocess.SubprocessError):
            clock_synced = False
    add("system_clock_synchronized", clock_synced,
        "system clock reports NTP synchronization" if clock_synced
        else "system clock synchronization could not be confirmed by timedatectl")

    failed = sum(not item["ok"] for item in checks)
    return {"ready": failed == 0, "failed": failed, "checks": checks,
            "scope": "local host readiness only; not a public-stream or uptime certification"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    args = parser.parse_args()
    report = run_preflight()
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
