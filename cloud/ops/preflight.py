#!/usr/bin/env python3
"""Validate local RF983 Cloud deployment prerequisites without printing secrets."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import json
import re

ROOT = Path(__file__).resolve().parents[2]
CLOUD = ROOT / "cloud"
sys.path.insert(0, str(CLOUD / "ops"))
from compose_image_pin_audit import audit_compose_images
ENV_FILE = CLOUD / ".env"
COMPOSE_FILE = CLOUD / "compose.yaml"
REQUIRED = ("MYSQL_DATABASE", "MYSQL_USER", "MYSQL_PASSWORD", "MYSQL_ROOT_PASSWORD")
PLACEHOLDERS = ("REPLACE_WITH_", "CHANGE_ME", "YOUR_", "EXAMPLE")
IMAGE_DIGEST = re.compile(r"^.+@sha256:[0-9a-f]{64}$")


def validate_production_images(compose_json: str) -> list[str]:
    """Require every resolved Compose service image to use an immutable SHA-256 digest."""
    try:
        document = json.loads(compose_json)
    except (TypeError, json.JSONDecodeError):
        return ["Docker Compose production image inventory is not valid JSON."]
    services = document.get("services") if isinstance(document, dict) else None
    if not isinstance(services, dict) or not services:
        return ["Docker Compose production image inventory has no services."]
    errors: list[str] = []
    for name, service in sorted(services.items()):
        image = service.get("image") if isinstance(service, dict) else None
        if not isinstance(image, str) or not IMAGE_DIGEST.fullmatch(image):
            errors.append(f"Production service {name} must use an immutable image@sha256 digest.")
    return errors


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("'").strip('"')
    return values


def validate(env_file: Path = ENV_FILE, run_compose: bool = True, production: bool = False) -> list[str]:
    errors: list[str] = []
    if not COMPOSE_FILE.is_file():
        errors.append("Compose file is missing.")
    try:
        env_stat = env_file.lstat()
    except OSError:
        errors.append("cloud/.env is missing or cannot be inspected; copy cloud/.env.example and generate unique secrets.")
        return errors
    if stat.S_ISLNK(env_stat.st_mode) or not stat.S_ISREG(env_stat.st_mode):
        errors.append("cloud/.env must be a regular file, not a symlink or special file.")
        return errors
    if env_stat.st_nlink != 1:
        errors.append("cloud/.env must not have additional hard links.")
        return errors
    if os.name != "nt":
        mode = env_stat.st_mode & 0o777
        if mode & 0o077:
            errors.append("cloud/.env permissions are too broad; use chmod 600 cloud/.env.")
    try:
        values = read_env(env_file)
    except (OSError, UnicodeError):
        errors.append("cloud/.env cannot be read.")
        return errors
    for key in REQUIRED:
        value = values.get(key, "")
        if not value:
            errors.append(f"Required setting {key} is missing.")
        elif any(marker in value.upper() for marker in PLACEHOLDERS):
            errors.append(f"Required setting {key} still contains a placeholder.")
    if values.get("MYSQL_PASSWORD") and values.get("MYSQL_PASSWORD") == values.get("MYSQL_ROOT_PASSWORD"):
        errors.append("Database user and root passwords must be different.")
    if production and not run_compose:
        errors.append("Production image validation requires Docker Compose configuration; --skip-compose is not allowed.")
    if run_compose and not errors:
        docker = shutil.which("docker")
        if not docker:
            errors.append("Docker CLI is not installed or not on PATH.")
        else:
            command = [docker, "compose", "--env-file", str(env_file), "-f", str(COMPOSE_FILE), "config"]
            if production:
                command.extend(["--format", "json"])
            else:
                command.append("--quiet")
            result = subprocess.run(
                command, cwd=ROOT, capture_output=True, text=True, check=False,
            )
            if result.returncode:
                errors.append("Docker Compose configuration validation failed; inspect local Docker output without sharing secrets.")
            else:
                if production:
                    errors.extend(validate_production_images(result.stdout))
                image_report = audit_compose_images(env_file, COMPOSE_FILE)
                if image_report.get("ready") is not True:
                    errors.append("Immutable container image audit failed; every service must use the reviewed digest-pinned image references.")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=ENV_FILE)
    parser.add_argument("--skip-compose", action="store_true", help="Only validate local env-file safety.")
    parser.add_argument("--production", action="store_true", help="Require immutable SHA-256 image digests for every resolved Compose service.")
    args = parser.parse_args()
    errors = validate(args.env_file, run_compose=not args.skip_compose, production=args.production)
    if errors:
        for error in errors:
            print(f"BLOCKED: {error}", file=sys.stderr)
        return 1
    if args.production:
        print("PASS: production configuration and immutable image references validated. This does not prove host, TLS, storage or service health.")
    else:
        print("PASS: local configuration checks passed. This does not prove host, TLS, storage or service health.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
