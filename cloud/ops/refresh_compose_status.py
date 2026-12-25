#!/usr/bin/env python3
"""Root-owned, allowlisted Docker Compose status snapshot writer for RF983 CLOUD."""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "cloud" / "compose.yaml"
REQUIRED = ("database", "redis", "nextcloud", "cron")
DEFAULT_ENV = Path("/etc/rf983-cloud/cloud.env")
DEFAULT_OUTPUT = Path("/run/rf983-cloud/compose-status.json")


def collect(docker: str, env_file: Path, runner=subprocess.run) -> dict[str, object]:
    result = runner(
        [docker, "compose", "--env-file", str(env_file), "-f", str(COMPOSE), "ps", "--format", "json"],
        cwd=ROOT, capture_output=True, text=True, timeout=10, check=False,
    )
    if result.returncode:
        raise RuntimeError("Compose status command failed.")
    services: dict[str, dict[str, str]] = {}
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        if not isinstance(item, dict):
            raise ValueError("Invalid Compose status row.")
        name = item.get("Service") or item.get("Name")
        if name not in REQUIRED or name in services:
            raise ValueError("Unexpected or duplicate Compose service.")
        state = str(item.get("State") or item.get("Status") or "unknown").lower()
        health = str(item.get("Health") or "").lower()
        if state not in {"running", "exited", "created", "restarting", "paused", "dead"}:
            state = "unknown"
        if health not in {"", "healthy", "unhealthy", "starting"}:
            health = "unknown"
        services[name] = {"state": state, "health": health}
    return {
        "observed_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "services": services,
    }


def write_snapshot(document: dict[str, object], output: Path) -> None:
    if not output.is_absolute():
        raise ValueError("Snapshot path must be absolute.")
    output.parent.mkdir(mode=0o750, parents=True, exist_ok=True)
    parent = output.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or stat.S_ISLNK(parent.st_mode):
        raise RuntimeError("Snapshot directory must be a real directory.")
    if parent.st_mode & 0o027:
        raise RuntimeError("Snapshot directory permissions are too broad.")
    if hasattr(os, "getegid") and parent.st_gid != os.getegid():
        raise RuntimeError("Snapshot directory group does not match the API reader group.")
    if hasattr(os, "geteuid") and parent.st_uid != os.geteuid():
        raise RuntimeError("Snapshot directory must be owned by the collector account.")
    payload = (json.dumps(document, separators=(",", ":"), sort_keys=True) + "\n").encode("utf-8")
    if len(payload) > 64 * 1024:
        raise ValueError("Snapshot exceeds its size limit.")
    fd, temporary = tempfile.mkstemp(prefix=".compose-status-", dir=output.parent)
    try:
        os.fchmod(fd, 0o640)
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, output)
        directory_fd = os.open(output.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def main() -> int:
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        print("BLOCKED: Compose status collector must run as root; do not grant Docker access to the API account.")
        return 2
    env_file = Path(os.environ.get("RF983_CLOUD_ENV_FILE", str(DEFAULT_ENV)))
    output = Path(os.environ.get("RF983_CLOUD_COMPOSE_STATUS_FILE", str(DEFAULT_OUTPUT)))
    try:
        env_info = env_file.lstat()
        if (not stat.S_ISREG(env_info.st_mode) or stat.S_ISLNK(env_info.st_mode)
                or env_info.st_mode & 0o077 or env_info.st_uid != 0):
            raise OSError("unsafe environment file")
    except OSError:
        print("BLOCKED: protected Compose environment file is unavailable or unsafe.")
        return 2
    docker = shutil.which("docker")
    if not docker:
        print("BLOCKED: Docker CLI is unavailable.")
        return 2
    try:
        document = collect(docker, env_file)
        write_snapshot(document, output)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, json.JSONDecodeError):
        print("BLOCKED: Compose status snapshot could not be safely refreshed.")
        return 2
    print("PASS: sanitized Compose status snapshot refreshed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
