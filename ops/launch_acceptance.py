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
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
OPS = ROOT / "ops"
if str(OPS) not in sys.path:
    sys.path.insert(0, str(OPS))

from website_deployment_audit import audit_site
from public_website_probe import probe_website
from public_api_probe import probe_public_api
from public_content_probe import probe_public_content
from full_operational_acceptance import run_operational_acceptance

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_CHECK_NAME = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,127}$")

# The full operational producer is a release boundary.  A syntactically valid
# report is not sufficient: every required safety domain and its evidence file
# must be represented before the orchestrator can accept operational GO.
_REQUIRED_OPERATIONAL_CHECKS = frozenset({
    "host_clock_synchronization",
    "host_runtime_readiness",
    "runtime_broadcast_rights",
    "backup_freshness",
    "state_backup_recovery",
    "media_backup_recovery",
    "operator_audit_integrity",
    "incident_source_availability",
    "public_audio_watchdog_health",
    "public_stream_release_gate",
})
_REQUIRED_OPERATIONAL_ARTIFACTS = frozenset({
    "host_clock_sync",
    "readiness",
    "runtime_rights_acceptance",
    "backup_freshness",
    "state_recovery_drill",
    "media_recovery_drill",
    "audit_integrity",
    "incident_sources",
    "public_audio_watchdog",
    "public_stream_acceptance",
})


def _validated_checks(report: dict, label: str) -> tuple[list[dict], dict, bool]:
    """Validate gate arithmetic and status instead of trusting summary flags."""
    checks = report.get("checks")
    summary = report.get("summary")
    if not isinstance(checks, list) or not checks or not isinstance(summary, dict):
        raise ValueError(label + " report has an invalid schema")
    safe_checks = []
    seen_names: set[str] = set()
    for item in checks:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("name"), str)
            or not _CHECK_NAME.fullmatch(item["name"])
        ):
            raise ValueError(label + " report contains an invalid check identity")
        if item["name"] in seen_names:
            raise ValueError(label + " report contains duplicate check names")
        seen_names.add(item["name"])
        if not isinstance(item.get("ok"), bool):
            raise ValueError(label + " report contains a non-boolean check result")
        if not isinstance(item.get("detail"), str):
            raise ValueError(label + " report contains an invalid check detail")
        safe_checks.append({
            "name": item["name"],
            "ok": item["ok"],
            "detail": item["detail"],
        })
    passed = sum(item["ok"] for item in safe_checks)
    failed = len(safe_checks) - passed
    expected = {"passed": passed, "failed": failed, "total": len(safe_checks)}
    for key, value in expected.items():
        actual = summary.get(key)
        if isinstance(actual, bool) or not isinstance(actual, int) or actual != value:
            raise ValueError(label + " report summary does not match its checks")
    ok = failed == 0
    if report.get("ok") is not ok or report.get("decision") != ("GO" if ok else "NO_GO"):
        raise ValueError(label + " report decision contradicts its checks")
    return safe_checks, expected, ok


def _summary(report: dict) -> dict:
    """Copy only validated, non-path-bearing operational result fields."""
    if not isinstance(report, dict):
        raise ValueError("operational acceptance report must be an object")
    safe_checks, summary, ok = _validated_checks(report, "operational acceptance")
    artifacts = report.get("artifacts")
    safe_artifacts = []
    if not isinstance(artifacts, list):
        raise ValueError("operational acceptance artifact manifest is invalid")
    seen_names: set[str] = set()
    for item in artifacts:
        if not isinstance(item, dict):
            raise ValueError("operational acceptance artifact entry is invalid")
        name, size, digest = item.get("name"), item.get("bytes"), item.get("sha256")
        if (not isinstance(name, str) or not name or name in seen_names
                or isinstance(size, bool) or not isinstance(size, int) or size <= 0
                or not isinstance(digest, str) or not _SHA256.fullmatch(digest)):
            raise ValueError("operational acceptance artifact entry is malformed")
        seen_names.add(name)
        safe_artifacts.append({"name": name, "bytes": size, "sha256": digest})
    check_names = {item["name"] for item in safe_checks}
    if check_names != _REQUIRED_OPERATIONAL_CHECKS:
        raise ValueError(
            "operational acceptance report does not contain the complete required check set"
        )
    if seen_names != _REQUIRED_OPERATIONAL_ARTIFACTS:
        raise ValueError(
            "operational acceptance report does not contain the complete required artifact set"
        )
    return {
        "ok": ok,
        "decision": "GO" if ok else "NO_GO",
        "summary": summary,
        "checks": safe_checks,
        "artifacts": safe_artifacts,
    }


def _website_summary(report: dict, expected_source_revision: str) -> dict:
    if not isinstance(report, dict):
        raise ValueError("website deployment audit report must be an object")
    source_revision = report.get("source_revision")
    revision_valid = (
        isinstance(source_revision, str)
        and re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", source_revision) is not None
    )
    expected_valid = (
        isinstance(expected_source_revision, str)
        and re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", expected_source_revision) is not None
    )
    if not revision_valid:
        raise ValueError("website deployment audit did not provide a verified source revision")
    checks = list(report.get("checks", []))
    checks.append({
        "name": "website_source_revision_alignment",
        "ok": expected_valid and source_revision == expected_source_revision,
        "detail": "deployed website source revision matches the approved release commit"
        if expected_valid and source_revision == expected_source_revision
        else "deployed website source revision is missing, invalid or differs from the approved release commit",
    })
    passed = sum(item.get("ok") is True for item in checks if isinstance(item, dict))
    summary = {"passed": passed, "failed": len(checks) - passed, "total": len(checks)}
    amended = dict(report)
    amended["checks"] = checks
    amended["summary"] = summary
    amended["ok"] = summary["failed"] == 0
    amended["decision"] = "GO" if amended["ok"] else "NO_GO"
    safe_checks, summary, ok = _validated_checks(amended, "website deployment")
    return {
        "ok": ok,
        "decision": "GO" if ok else "NO_GO",
        "summary": summary,
        "checks": safe_checks,
        "source_revision": source_revision,
        "scope": report.get("scope") if isinstance(report.get("scope"), str) else
                 "static website deployment audit",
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
    site_audit_fn: Callable[..., dict] = audit_site,
    website_probe_fn: Callable[..., dict] = probe_website,
    public_api_probe_fn: Callable[..., dict] | None = None,
    public_content_probe_fn: Callable[..., dict] | None = None,
    operational_fn: Callable[..., dict] = run_operational_acceptance,
) -> dict:
    """Gate the expensive live acceptance sequence on a clean deployed site."""
    # Launch acceptance must not be weakened with near-zero live checks.
    # Keep these floors aligned with the documented production rehearsal.
    if isinstance(soak_seconds, bool) or not isinstance(soak_seconds, int) or not 300 <= soak_seconds <= 86400:
        raise ValueError("launch soak_seconds must be between 300 and 86400")
    if isinstance(listeners, bool) or not isinstance(listeners, int) or not 5 <= listeners <= 100:
        raise ValueError("launch listeners must be between 5 and 100")
    if isinstance(audio_seconds, bool) or not isinstance(audio_seconds, int) or not 30 <= audio_seconds <= 86365:
        raise ValueError("launch audio_seconds must be between 30 and 86365")

    environment = dict(os.environ if env is None else env)
    if env is not None and "RF983_EXPECTED_WEBSITE_SOURCE_REVISION" not in environment:
        inherited_revision = os.environ.get("RF983_EXPECTED_WEBSITE_SOURCE_REVISION")
        if inherited_revision is not None:
            environment["RF983_EXPECTED_WEBSITE_SOURCE_REVISION"] = inherited_revision
    checks: list[dict] = []

    # Use the same canonical listener variable as public_endpoint_audit.py.
    # The legacy STREAM_URL alias is accepted only when it exactly agrees.
    public_stream_url = environment.get("RF983_PUBLIC_STREAM_URL", "")
    public_api_base_url = environment.get("RF983_PUBLIC_API_BASE_URL", "")
    legacy_stream_url = environment.get("STREAM_URL", "")
    expected_website_revision_value = environment.get("RF983_EXPECTED_WEBSITE_SOURCE_REVISION", "")
    expected_website_revision = expected_website_revision_value.strip() if isinstance(expected_website_revision_value, str) else ""
    stream_config_error = (
        not isinstance(public_stream_url, str) or not public_stream_url.strip()
        or not isinstance(public_api_base_url, str) or not public_api_base_url.strip()
        or (legacy_stream_url and (
            not isinstance(legacy_stream_url, str)
            or legacy_stream_url.strip() != public_stream_url.strip()
        ))
    )
    if stream_config_error:
        website = {
            "ok": False,
            "decision": "NO_GO",
            "summary": {"passed": 0, "failed": 1, "total": 1},
            "checks": [{
                "name": "public_stream_environment_alignment",
                "ok": False,
                "detail": "RF983_PUBLIC_STREAM_URL and RF983_PUBLIC_API_BASE_URL are required; any legacy STREAM_URL must match the canonical stream URL exactly",
            }],
            "scope": "public endpoint environment consistency gate",
        }
        website_ok = False
    else:
        try:
            website = _website_summary(site_audit_fn(
                site_root,
                expected_stream_url=public_stream_url.strip(),
                expected_api_base_url=public_api_base_url.strip(),
            ), expected_website_revision)
            website_ok = website["ok"]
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
                "scope": "static website deployment audit",
            }
            website_ok = False

    website["checked_at"] = datetime.now(timezone.utc).isoformat()
    checks.append({
        "name": "deployed_website",
        "ok": website_ok,
        "detail": "deployed website static audit passed"
        if website_ok else "deployed website static audit failed; live acceptance was not started",
    })

    live_website: dict
    if website_ok:
        public_url = environment.get("RF983_PUBLIC_WEBSITE_URL", "").strip()
        try:
            if not public_url:
                raise ValueError("RF983_PUBLIC_WEBSITE_URL is required")
            live_website = website_probe_fn(public_url)
            live_checks, live_counts, live_ok = _validated_checks(live_website, "live public website")
            live_website = {
                "ok": live_ok,
                "decision": "GO" if live_ok else "NO_GO",
                "summary": live_counts,
                "checks": live_checks,
                "scope": "point-in-time public HTTPS reachability and HTML response",
            }
        except Exception as exc:
            live_website = {
                "ok": False,
                "decision": "NO_GO",
                "summary": {"passed": 0, "failed": 1, "total": 1},
                "checks": [{
                    "name": "public_website_live_probe",
                    "ok": False,
                    "detail": "public website probe could not complete (" + type(exc).__name__ + ")",
                }],
                "scope": "point-in-time public HTTPS reachability and HTML response",
            }
    else:
        live_website = {
            "ok": False,
            "decision": "NO_GO",
            "skipped": True,
            "summary": {"passed": 0, "failed": 1, "total": 1},
            "checks": [{
                "name": "public_website_live_probe",
                "ok": False,
                "detail": "not run because the static website audit failed",
            }],
            "scope": "point-in-time public HTTPS reachability and HTML response",
        }

    live_website["checked_at"] = datetime.now(timezone.utc).isoformat()
    checks.append({
        "name": "public_website_live_reachability",
        "ok": live_website["ok"],
        "detail": "public website HTTPS probe passed"
        if live_website["ok"] else "public website HTTPS probe failed; operational acceptance was not started",
    })

    public_api: dict
    if website_ok and live_website["ok"]:
        try:
            api_probe = public_api_probe_fn or probe_public_api
            public_api = api_probe(public_api_base_url.strip())
            api_checks, api_counts, api_ok = _validated_checks(public_api, "public live API")
            public_api = {
                "ok": api_ok,
                "decision": "GO" if api_ok else "NO_GO",
                "summary": api_counts,
                "checks": api_checks,
                "scope": "point-in-time read-only HTTPS /api/live contract probe",
            }
        except Exception as exc:
            public_api = {
                "ok": False,
                "decision": "NO_GO",
                "summary": {"passed": 0, "failed": 1, "total": 1},
                "checks": [{
                    "name": "public_api_probe",
                    "ok": False,
                    "detail": "public live API probe could not complete (" + type(exc).__name__ + ")",
                }],
                "scope": "point-in-time read-only HTTPS /api/live contract probe",
            }
    else:
        public_api = {
            "ok": False,
            "decision": "NO_GO",
            "skipped": True,
            "summary": {"passed": 0, "failed": 1, "total": 1},
            "checks": [{
                "name": "public_api_probe",
                "ok": False,
                "detail": "not run because static website, live website or public API acceptance did not pass",
            }],
            "scope": "point-in-time read-only HTTPS /api/live contract probe",
        }

    public_api["checked_at"] = datetime.now(timezone.utc).isoformat()
    checks.append({
        "name": "public_live_api_contract",
        "ok": public_api["ok"],
        "detail": "public live API contract probe passed"
        if public_api["ok"] else "public live API contract probe failed or was skipped",
    })

    public_content: dict
    if website_ok and live_website["ok"] and public_api["ok"]:
        try:
            content_probe = public_content_probe_fn or probe_public_content
            public_content = content_probe(public_api_base_url.strip())
            content_checks, content_counts, content_ok = _validated_checks(
                public_content, "public schedule and Malayalam news feeds"
            )
            public_content = {
                "ok": content_ok,
                "decision": "GO" if content_ok else "NO_GO",
                "summary": content_counts,
                "checks": content_checks,
                "scope": "point-in-time read-only HTTPS public schedule and Malayalam-news contract probes",
            }
        except Exception as exc:
            public_content = {
                "ok": False,
                "decision": "NO_GO",
                "summary": {"passed": 0, "failed": 1, "total": 1},
                "checks": [{
                    "name": "public_content_probe",
                    "ok": False,
                    "detail": "public schedule/news probe could not complete (" + type(exc).__name__ + ")",
                }],
                "scope": "point-in-time read-only HTTPS public schedule and Malayalam-news contract probes",
            }
    else:
        public_content = {
            "ok": False,
            "decision": "NO_GO",
            "skipped": True,
            "summary": {"passed": 0, "failed": 1, "total": 1},
            "checks": [{
                "name": "public_content_probe",
                "ok": False,
                "detail": "not run because website or public live API acceptance did not pass",
            }],
            "scope": "point-in-time read-only HTTPS public schedule and Malayalam-news contract probes",
        }

    public_content["checked_at"] = datetime.now(timezone.utc).isoformat()
    checks.append({
        "name": "public_schedule_and_malayalam_news",
        "ok": public_content["ok"],
        "detail": "public schedule and Malayalam-news feed contracts passed"
        if public_content["ok"] else "public schedule or Malayalam-news feed contract failed or was skipped",
    })

    operational: dict
    if website_ok and live_website["ok"] and public_api["ok"] and public_content["ok"]:
        try:
            operational = _summary(operational_fn(
                stream_url=public_stream_url.strip(),
                media_root=media_root,
                output_dir=output_dir,
                env=environment,
                soak_seconds=soak_seconds,
                listeners=listeners,
                audio_seconds=audio_seconds,
            ))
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
            "reason": "one or more public website, live API or public content acceptance gates did not pass",
            "summary": {"passed": 0, "failed": 1, "total": 1},
            "checks": [{
                "name": "operational_acceptance",
                "ok": False,
                "detail": "not run because static or live public website acceptance did not pass",
            }],
            "artifacts": [],
        }

    operational["checked_at"] = datetime.now(timezone.utc).isoformat()
    checks.append({
        "name": "full_operational_acceptance",
        "ok": operational.get("ok") is True,
        "detail": "host, recovery, rights and public-stream acceptance passed"
        if operational.get("ok") is True else "full operational acceptance failed or was skipped",
    })
    failed = sum(not item["ok"] for item in checks)
    # Timestamp the completed evidence bundle, not the start of a potentially
    # long soak/listener/audio rehearsal.
    generated_at = datetime.now(timezone.utc).isoformat()
    return {
        "schema_version": 2,
        "generated_at": generated_at,
        "decision": "GO" if failed == 0 else "NO_GO",
        "ok": failed == 0,
        "summary": {"passed": len(checks) - failed, "failed": failed, "total": len(checks)},
        "checks": checks,
        "website_deployment": website,
        "public_website_live": live_website,
        "public_live_api": public_api,
        "public_content_feeds": public_content,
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
