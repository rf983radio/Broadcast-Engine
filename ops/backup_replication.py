#!/usr/bin/env python3
"""Replicate verified RF983 backups to a second self-controlled Linux host over SSH."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shlex
import stat
import subprocess
import sys
from pathlib import Path, PurePosixPath

from unified_disaster_recovery_audit import audit_disaster_recovery

HOST_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@-]{0,252}$")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def _validate_target(host: str, destination: str, port: int, identity_file: str | None) -> tuple[str, str]:
    if (not isinstance(host, str) or not HOST_PATTERN.fullmatch(host) or host.startswith("-")
            or host.count("@") > 1 or any(not part for part in host.split("@"))):
        raise ValueError("host must be a hostname, SSH config alias, or user@hostname")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("SSH port must be an integer between 1 and 65535")
    if not isinstance(destination, str) or not destination.startswith("/") or any(ord(c) < 32 or ord(c) == 127 for c in destination):
        raise ValueError("remote destination must be an absolute path without control characters")
    remote = PurePosixPath(destination)
    if remote == PurePosixPath("/") or ".." in remote.parts:
        raise ValueError("remote destination must be a non-root path without parent traversal")
    if identity_file:
        key = Path(identity_file)
        if key.is_symlink() or not key.is_file():
            raise ValueError("SSH identity file must be a regular, non-symlink file")
        if os.name == "posix" and stat.S_IMODE(key.stat().st_mode) & 0o077:
            raise ValueError("SSH identity file permissions must be owner-only")
    return host, remote.as_posix()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stable_source_digest(path: Path) -> tuple[str, int]:
    """Hash a private regular archive and reject replacement or mutation while reading."""
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or path.is_symlink():
        raise ValueError("backup source must remain a regular non-symlink file")
    if os.name == "posix" and stat.S_IMODE(before.st_mode) & 0o077:
        raise PermissionError("backup source permissions must be owner-only")
    digest = _sha256(path)
    after = path.lstat()
    identity_before = (before.st_dev, before.st_ino, before.st_size,
                       before.st_mtime_ns, before.st_ctime_ns)
    identity_after = (after.st_dev, after.st_ino, after.st_size,
                      after.st_mtime_ns, after.st_ctime_ns)
    if not stat.S_ISREG(after.st_mode) or path.is_symlink() or identity_before != identity_after:
        raise RuntimeError("backup source changed while its integrity digest was calculated")
    return digest, before.st_size


def _ssh_base(host: str, port: int, identity_file: str | None) -> list[str]:
    command = [
        "ssh", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
        "-oConnectTimeout=10", "-p", str(port),
    ]
    if identity_file:
        command.extend(["-i", identity_file])
    command.append(host)
    return command


def replicate_backups(
    state_directory: Path,
    media_directory: Path,
    *,
    host: str,
    remote_directory: str,
    port: int = 22,
    identity_file: str | None = None,
    apply: bool = False,
    state_max_age_hours: float = 36,
    media_max_age_hours: float = 192,
    runner=subprocess.run,
) -> dict:
    """Audit all local archives, then optionally copy and remotely hash-verify them.

    The default is a dry-run. Existing remote files are never deleted or pruned.
    """
    host, remote_directory = _validate_target(host, remote_directory, port, identity_file)
    audit = audit_disaster_recovery(
        Path(state_directory), Path(media_directory),
        state_max_age_hours=state_max_age_hours,
        media_max_age_hours=media_max_age_hours,
    )
    if not audit["ready"]:
        return {
            "schema_version": 1, "ready": False, "decision": "NO_GO",
            "mode": "apply" if apply else "dry-run",
            "reason": "local backup audit did not pass; no remote connection attempted",
            "audit": audit, "transferred": [],
            "summary": {"archives_selected": 0, "bytes_selected": 0},
        }

    archives: list[Path] = []
    for section, directory in ((audit["state"], Path(state_directory)),
                               (audit["media"], Path(media_directory))):
        for item in section["archives"]:
            if item["valid"]:
                archives.append(directory / item["name"])
    archives.sort(key=lambda path: (path.parent.as_posix(), path.name))

    report = {
        "schema_version": 1,
        "ready": True,
        "decision": "GO",
        "mode": "apply" if apply else "dry-run",
        "target": {"host": host, "port": port, "directory": remote_directory},
        "summary": {"archives_selected": len(archives), "bytes_selected": sum(item["bytes"] for section in (audit["state"], audit["media"]) for item in section["archives"] if item["valid"])},
        "transferred": [],
        "remote_retention": "append-only; no remote archive is deleted or pruned",
        "scope": "verified local state/media archive replication over strict-host-key SSH; remote SHA-256 is checked after each transfer; this does not prove a restore drill, independent physical/site failure domain, or public service recovery",
    }
    if not apply:
        report["next_step"] = "Review this plan, then rerun with --apply to transfer."
        return report

    snapshots = {source: _stable_source_digest(source) for source in archives}
    ssh = _ssh_base(host, port, identity_file)
    mkdir_command = "umask 077 && install -d -m 0700 -- " + shlex.quote(remote_directory)
    result = runner(ssh + [mkdir_command], capture_output=True, text=True, check=False, timeout=30)
    if result.returncode != 0:
        raise RuntimeError("remote destination preparation failed; check SSH access and host keys")

    rsh = shlex.join(_ssh_base_without_target(port, identity_file))
    for source in archives:
        remote_path = remote_directory.rstrip("/") + "/" + source.name
        # Upload under a unique temporary name, then publish with an atomic
        # hard-link operation. Unlike rsync directly to the final name, ln
        # refuses to replace an existing recovery point.
        temporary_path = (
            remote_directory.rstrip("/") + "/." + source.name
            + ".upload-" + secrets.token_hex(12)
        )
        remote_destination = host + ":" + shlex.quote(temporary_path)
        try:
            rsync = [
                "rsync", "--archive", "--checksum", "--delay-updates",
                "--no-owner", "--no-group", "--no-perms", "--chmod=F600",
                "-e", rsh, "--", str(source), remote_destination,
            ]
            copied = runner(rsync, capture_output=True, text=True, check=False, timeout=3600)
            if copied.returncode != 0:
                raise RuntimeError("backup transfer failed; remote archive was not accepted")
            expected, expected_size = snapshots[source]
            current_digest, current_size = _stable_source_digest(source)
            if current_digest != expected or current_size != expected_size:
                raise RuntimeError("backup source changed during transfer; remote copy is not accepted")
            verify_command = "sha256sum -- " + shlex.quote(temporary_path)
            checked = runner(ssh + [verify_command], capture_output=True, text=True, check=False, timeout=30)
            if checked.returncode != 0:
                raise RuntimeError("remote checksum command failed; archive was not accepted")
            remote_digest = (checked.stdout or "").split()[0] if (checked.stdout or "").split() else ""
            if not SHA256_PATTERN.fullmatch(remote_digest) or remote_digest != expected:
                raise RuntimeError("remote SHA-256 mismatch; archive was not accepted")
            publish_command = (
                "chmod 0600 -- " + shlex.quote(temporary_path)
                + " && ln -- " + shlex.quote(temporary_path) + " " + shlex.quote(remote_path)
                + " && rm -- " + shlex.quote(temporary_path)
            )
            published = runner(ssh + [publish_command], capture_output=True, text=True, check=False, timeout=30)
            if published.returncode != 0:
                raise RuntimeError(
                    "remote archive already exists or atomic publication failed; "
                    "existing recovery points are never overwritten"
                )
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            # Remove only this run's uniquely named temporary upload. Never
            # remove or alter a final archive during failure cleanup.
            cleanup = "rm -f -- " + shlex.quote(temporary_path)
            try:
                runner(ssh + [cleanup], capture_output=True, text=True, check=False, timeout=30)
            except (OSError, subprocess.SubprocessError):
                pass
            raise
        report["transferred"].append({
            "name": source.name, "bytes": expected_size,
            "sha256": expected, "remote_verified": True,
            "published_without_overwrite": True,
        })
    report["summary"]["archives_transferred"] = len(report["transferred"])
    report["summary"]["bytes_transferred"] = sum(item["bytes"] for item in report["transferred"])
    return report


def _ssh_base_without_target(port: int, identity_file: str | None) -> list[str]:
    command = [
        "ssh", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
        "-oConnectTimeout=10", "-p", str(port),
    ]
    if identity_file:
        command.extend(["-i", identity_file])
    return command


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-directory", default=os.environ.get("RF983_BACKUP_DIR", "/var/backups/rf983"))
    parser.add_argument("--media-directory", default=os.environ.get("RF983_MEDIA_BACKUP_DIR", "/var/backups/rf983/media"))
    parser.add_argument("--host", required=True, help="SSH config alias, hostname, or user@hostname")
    parser.add_argument("--remote-directory", required=True, help="absolute destination on the self-controlled backup host")
    parser.add_argument("--port", type=int, default=22)
    parser.add_argument("--identity-file", help="optional owner-only SSH private-key file")
    parser.add_argument("--state-max-age-hours", type=float, default=36)
    parser.add_argument("--media-max-age-hours", type=float, default=192)
    parser.add_argument("--apply", action="store_true", help="perform transfers; without this flag the command is dry-run")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        report = replicate_backups(
            Path(args.state_directory), Path(args.media_directory),
            host=args.host, remote_directory=args.remote_directory,
            port=args.port, identity_file=args.identity_file, apply=args.apply,
            state_max_age_hours=args.state_max_age_hours,
            media_max_age_hours=args.media_max_age_hours,
        )
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        payload = {"ready": False, "decision": "NO_GO", "error": type(exc).__name__, "detail": str(exc)}
        print(json.dumps(payload, ensure_ascii=False, indent=2), file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else
          f"Decision: {report['decision']} ({report['mode']}); "
          f"{report['summary']['archives_selected']} verified archive(s) selected.")
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
