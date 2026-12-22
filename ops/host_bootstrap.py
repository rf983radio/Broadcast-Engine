#!/usr/bin/env python3
"""Prepare a Debian/Ubuntu host for RF983 without enabling public services.

This tool installs OS packages, creates the dedicated service account and
persistent directories, installs the existing systemd unit files, and copies
the example environment only when no local environment file exists. It never
writes passwords, opens firewall ports, edits Icecast configuration, or starts
services.
"""
from __future__ import annotations

import argparse
import os
import platform
import subprocess
import sys
from pathlib import Path
from typing import Callable

REPO_PATH = Path("/opt/rf983/Broadcast-Engine")
ENV_PATH = Path("/etc/rf983/rf983.env")
UNIT_NAMES = (
    "rf983-control.service",
    "rf983-playout.service",
    "rf983-monitor.service",
    "rf983-watchdog.service",
    "rf983-backup.service",
    "rf983-backup.timer",
    "rf983-media-backup.service",
    "rf983-media-backup.timer",
    "rf983-egress.service",
    "rf983-egress.timer",
    "rf983-recovery.service",
    "rf983-recovery.timer",
)
DIRECTORIES = (
    ("/var/lib/rf983", "0750"),
    ("/var/lib/rf983/media", "0750"),
    ("/var/backups/rf983", "0700"),
    ("/var/backups/rf983/media", "0700"),
    ("/var/log/rf983", "0750"),
)


def package_commands(os_id: str) -> list[list[str]]:
    if os_id not in {"debian", "ubuntu"}:
        raise ValueError("Only Debian and Ubuntu hosts are currently supported")
    return [
        ["apt-get", "update"],
        ["apt-get", "install", "-y", "python3", "ffmpeg", "icecast2", "nginx"],
    ]


def build_plan(repo_root: str | Path, *, install_packages: bool = False) -> list[list[str]]:
    root = Path(repo_root).resolve()
    if root != REPO_PATH:
        raise ValueError(f"Repository must be installed at {REPO_PATH}; got {root}")
    required = [root / "engine" / "server.py", root / "engine" / "playout.py",
                root / "ops" / "rf983.env.example", root / "ops" / "recovery_controller.py"]
    required.extend(root / "ops" / name for name in UNIT_NAMES)
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise ValueError("Repository checkout is incomplete: " + ", ".join(missing))

    commands: list[list[str]] = []
    if install_packages:
        os_id = platform.freedesktop_os_release().get("ID", "").lower()
        commands.extend(package_commands(os_id))
    commands.extend([
        ["getent", "passwd", "rf983"],
        ["useradd", "--system", "--user-group", "--home-dir", "/var/lib/rf983",
         "--shell", "/usr/sbin/nologin", "rf983"],
    ])
    for path, mode in DIRECTORIES:
        commands.append(["install", "-d", "-o", "rf983", "-g", "rf983", "-m", mode, path])
    commands.extend([
        ["install", "-d", "-o", "root", "-g", "rf983", "-m", "0750", "/etc/rf983"],
        ["install", "-o", "root", "-g", "rf983", "-m", "0640",
         str(root / "ops" / "rf983.env.example"), str(ENV_PATH)],
    ])
    commands.append(["install", "-o", "root", "-g", "root", "-m", "0755",
                     str(root / "ops" / "recovery_controller.py"),
                     "/usr/local/libexec/rf983-recovery-controller.py"])
    for name in UNIT_NAMES:
        commands.append(["install", "-o", "root", "-g", "root", "-m", "0644",
                         str(root / "ops" / name), f"/etc/systemd/system/{name}"])
    commands.append(["systemctl", "daemon-reload"])
    return commands


def run_package_install(
    command: list[str],
    *,
    run: Callable = subprocess.run,
    policy_path: str | Path = "/usr/sbin/policy-rc.d",
):
    """Install APT packages without allowing maintainer scripts to start daemons.

    A pre-existing administrator policy is never replaced. If no policy exists,
    a temporary, executable policy-rc.d returns 101 (action denied) for service
    start requests and is removed even when APT fails or raises. The policy is
    written with real line endings so Debian's maintainer-script runner can
    execute it as a shell script.
    """
    policy = Path(policy_path)
    created_policy = False
    try:
        try:
            descriptor = os.open(
                str(policy), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o755
            )
        except FileExistsError:
            # Respect the host administrator's existing service-start policy.
            pass
        else:
            created_policy = True
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write("#!/bin/sh\n# Temporary RF983 bootstrap guard\nexit 101\n")
        environment = os.environ.copy()
        environment["DEBIAN_FRONTEND"] = "noninteractive"
        return run(command, check=False, env=environment)
    finally:
        if created_policy:
            policy.unlink(missing_ok=True)


def execute_plan(
    commands: list[list[str]],
    *,
    run: Callable = subprocess.run,
    exists: Callable[[str | Path], bool] = Path.exists,
) -> None:
    account_exists = False
    for command in commands:
        if command[0] == "getent":
            result = run(command, capture_output=True, text=True, check=False)
            if result.returncode == 0:
                account_exists = True
            elif result.returncode == 2:
                account_exists = False
            else:
                raise RuntimeError("Unable to check the rf983 service account")
            continue
        if command[0] == "useradd" and account_exists:
            continue
        if command[0] == "install" and command[-1] == str(ENV_PATH) and exists(ENV_PATH):
            continue
        if command[:2] == ["apt-get", "install"]:
            result = run_package_install(command, run=run)
        else:
            result = run(command, check=False)
        if result.returncode != 0:
            raise RuntimeError(f"Host setup command failed: {command[0]} (exit {result.returncode})")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--install-packages", action="store_true",
                        help="install Python, FFmpeg, Icecast and Nginx using apt")
    parser.add_argument("--prepare-host", action="store_true",
                        help="create account/directories and install systemd units")
    parser.add_argument("--all", action="store_true",
                        help="install packages and prepare the host")
    parser.add_argument("--plan", action="store_true",
                        help="show the commands without executing them")
    args = parser.parse_args()
    if not (args.install_packages or args.prepare_host or args.all or args.plan):
        parser.error("choose --install-packages, --prepare-host, --all or --plan")
    try:
        os_id = platform.freedesktop_os_release().get("ID", "").lower()
        if args.all or (args.plan and not args.install_packages and not args.prepare_host):
            commands = build_plan(args.repo_root, install_packages=True)
        elif args.install_packages and not args.prepare_host:
            commands = package_commands(os_id)
        else:
            commands = build_plan(args.repo_root, install_packages=args.install_packages)
        if args.plan:
            for command in commands:
                print(" ".join(command))
            print("No commands executed.")
            return 0
        if os.geteuid() != 0:
            raise PermissionError("Run host preparation with sudo/root")
        execute_plan(commands)
    except (OSError, ValueError, RuntimeError, PermissionError) as exc:
        print(f"RF983 host bootstrap failed: {exc}", file=sys.stderr)
        return 1
    print("Host preparation complete. Review /etc/rf983/rf983.env before enabling any unit.")
    print("No service was enabled or started; no firewall or Icecast configuration was changed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
