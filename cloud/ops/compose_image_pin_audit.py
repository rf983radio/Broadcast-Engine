#!/usr/bin/env python3
"""Fail closed unless every resolved RF983 CLOUD Compose image is digest-pinned."""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable

DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")


def is_immutable_image_reference(reference: str) -> bool:
    """Require a non-empty tagged image reference followed by a lowercase SHA-256 digest."""
    if not isinstance(reference, str) or not reference or reference.strip() != reference:
        return False
    if reference.count("@") != 1:
        return False
    image, digest = reference.rsplit("@", 1)
    if not DIGEST.fullmatch(digest) or not image:
        return False
    final_component = image.rsplit("/", 1)[-1]
    if ":" not in final_component:
        return False
    tag = final_component.rsplit(":", 1)[-1]
    return bool(tag) and tag.lower() not in {"latest"}


def audit_compose_images(
    env_file: str | Path,
    compose_file: str | Path,
    *,
    run: Callable = subprocess.run,
) -> dict:
    """Resolve images using Compose without printing environment values or stderr."""
    command = [
        "docker", "compose", "--env-file", str(env_file),
        "-f", str(compose_file), "config", "--images",
    ]
    result = run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        return {
            "schema_version": 1,
            "ready": False,
            "failed": 1,
            "images": [],
            "error": "Docker Compose could not resolve the configured image references; check the private env file and Compose configuration.",
        }
    images = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    invalid = [image for image in images if not is_immutable_image_reference(image)]
    if len(images) != 4 or len(set(images)) != 3:
        invalid.append("<expected four service images with one shared Nextcloud web/cron image>")
    if not images:
        invalid = ["<no images resolved>"]
    return {
        "schema_version": 1,
        "ready": not invalid,
        "failed": len(invalid),
        "image_count": len(images),
        "images": images if not invalid else [],
        "invalid_image_count": len(invalid),
        "error": "Every service image must use a reviewed tag@sha256:<64 lowercase hex> reference." if invalid else None,
        "scope": "read-only Docker Compose image-reference resolution; does not pull, scan, attest or deploy images",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", default="cloud/.env")
    parser.add_argument("--compose-file", default="cloud/compose.yaml")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        report = audit_compose_images(args.env_file, args.compose_file)
    except OSError:
        print("RF983 image pin audit failed: Docker Compose could not be executed.", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("RF983 CLOUD image pin audit: " + ("READY" if report["ready"] else "BLOCKED"))
        if report["ready"]:
            for image in report["images"]:
                print("  " + image)
        else:
            print(report["error"])
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
