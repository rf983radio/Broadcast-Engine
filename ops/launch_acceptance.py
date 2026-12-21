#!/usr/bin/env python3
"""Run RF983's ordered, fail-closed launch acceptance sequence.

The public website deployment audit runs first. Full host/recovery/rights/public
stream acceptance runs only when the deployed website passes its static gate.
This tool never starts, stops, restarts or configures a service.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
OPS = ROOT / "ops"
if str(OPS) not in sys.path:
    sys.path.insert(0, str(OPS))

from website_deployment_audit import audit_site
from full_operational_acceptance import run_operational_acceptance


def _summary(report: dict) -> dict:
    """Copy only the public, non-path-bearing operational result fields."""
    checks = report.get("checks")
    artifacts = report.get("artifacts")
    summary = report.get("summary")
    if not isinstance(checks, list) or not isinstance(summary, dict):
        raise ValueError("operational acceptance report has an invalid schema")
    safe_checks = []
    for item in checks:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            raise ValueError("operational acceptance contains an invalid check")
        safe_checks.append({
            "name": item["name"],
            "ok": item.get("ok") is True,
            "detail": item.get("detail") if isinstance(item.get("detail"), str) else "check failed",
        })
    safe_artifacts = []
    if artifacts is not None:
        if not isinstance(artifacts, list):
            raise ValueError("operational acceptance artifact manifest is invalid")
        for item in artifacts:
            if not isinstance(item, dict):
                raise ValueError("operational acceptance artifact entry is invalid")
            safe_artifacts.append({
                "name": item.get("name"),
                "bytes": item.get("bytes"),
                "sha256": item.get("sha256"),
            })
    ok = report.get("ok") is True and report.get("decision") == "GO"
    return {
        "ok": ok,
        "decision": "GO" if ok else "NO_GO",
        "summary": {
            "passed": summary.get("passed"),
            "failed": summary.get("failed"),
            "total": summary.get("total"),
        },
        "checks": safe_checks,
        "artifacts": safe_artifacts,
    }


def run_launch_acceptance(
    *,
    site_root: Path,
    media_root: Path,
    output_dir: Path,
    env: dict[str, str] | None = None,
    soak_seconds: int = 300,
    listeners: int = 5,
    audio_seconds: int = 30,
    site_audit_fn: Callable[[Path], dict] = audit_site,
    operational_fn: Callable[..., dict] = run_operational_acceptance,
) -> dict:
    """Gate the expensive live acceptance sequence on a clean deployed site."""
    environment = dict(os.environ if env is None else env)
    generated_at = datetime.now(timezone.utc).isoformat()
    checks: list[dict] = []

    try:
        website = site_audit_fn(site_root)
        if not isinstance(website, dict) or not isinstance(website.get("checks"), list):
            raise ValueError("website deployment audit returned an invalid report")
        website_ok = website.get("ok") is True and website.get("decision") == "GO"
    except Exception as exc:
        website = {
            "ok": False,
            "decision": "NO_GO",
            "summary": {"passed": 0, "failed": 1, "total": 1},
            "checks": [{
                "name": "website_deployment_audit",
                "ok": False,
                "detail": "website audit could not complete (" + type(exc).__name__ + ")",
            }],
        }
        website_ok = False

    checks.append({
        "name": "deployed_website",
        "ok": website_ok,
        "detail": "deployed website static audit passed"
        if website_ok else "deployed website static audit failed; live acceptance was not started",
    })

    operational: dict
    if website_ok:
        try:
            raw_operational = operational_fn(
                stream_url=environment.get("STREAM_URL", ""),
                media_root=media_root,
                output_dir=output_dir,
                env=environment,
                soak_seconds=soak_seconds,
                listeners=listeners,
                audio_seconds=audio_seconds,
            )
            operational = _summary(raw_operational)
        except Exception as exc:
            operational = {
                "ok": False,
                "decision": "NO_GO",
                "summary": {"passed": 0, "failed": 1, "total": 1},
                "checks": [{
                    "name": "operational_acceptance",
                    "ok": False,
                    "detail": "operational acceptance could not complete (" + type(exc).__name__ + ")",
                }],
                "artifacts": [],
            }
    else:
        operational = {
            "ok": False,
            "decision": "NO_GO",
            "skipped": True,
            "reason": "website deployment audit did not pass",
            "summary": {"passed": 0, "failed": 1, "total": 1},
            "checks": [{
                "name": "operational_acceptance",
                "ok": False,
                "detail": "not run because the deployed website is not launch-ready",
            }],
            "artifacts": [],
        }

    checks.append({
        "name": "full_operational_acceptance",
        "ok": operational.get("ok") is True,
        "detail": "host, recovery, rights and public-stream acceptance passed"
        if operational.get("ok") is True else "full operational acceptance failed or was skipped",
    })
    failed = sum(not item["ok"] for item in checks)
    return {
        "schema_version": 1,
        "generated_at": generated_at,
        "decision": "GO" if failed == 0 else "NO_GO",
        "ok": failed == 0,
        "summary": {"passed": len(checks) - failed, "failed": failed, "total": len(checks)},
        "checks": checks,
        "website_deployment": website,
        "operational_acceptance": operational,
        "scope": (
            "point-in-time launch acceptance; read-only with respect to service lifecycle and deployment; "
            "GO reflects supplied host, recovery, rights and actual public-listener evidence only"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-root", required=True,
                        help="absolute path to the actual deployed website document root")
    parser.add_argument("--media-root", default=os.environ.get("RF983_MEDIA_ROOT", "/var/lib/rf983/media"))
    parser.add_argument("--output-dir", default=os.environ.get("RF983_ACCEPTANCE_DIR", "/var/lib/rf983/acceptance"))
    parser.add_argument("--soak-seconds", type=int, default=300)
    parser.add_argument("--listeners", type=int, default=5)
    parser.add_argument("--audio-seconds", type=int, default=30)
    args = parser.parse_args()
    try:
        report = run_launch_acceptance(
            site_root=Path(args.site_root),
            media_root=Path(args.media_root),
            output_dir=Path(args.output_dir),
            soak_seconds=args.soak_seconds,
            listeners=args.listeners,
            audio_seconds=args.audio_seconds,
        )
    except (OSError, ValueError, PermissionError) as exc:
        print("RF983 launch acceptance could not start: " + type(exc).__name__, file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
