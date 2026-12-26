#!/usr/bin/env python3
"""Validate that RF983 launch acceptance evidence is fresh and internally consistent.

This is a read-only final-decision guard. It consumes a report emitted by
ops/launch_acceptance.py; it does not run probes or change production services.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

MAX_REPORT_BYTES = 1024 * 1024
REQUIRED_CHECKS = {
    "deployed_website",
    "public_website_live_reachability",
    "public_live_api_contract",
    "public_schedule_and_malayalam_news",
    "full_operational_acceptance",
}

REQUIRED_OPERATIONAL_ARTIFACTS = {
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
}
_SHA256 = re.compile(r"^[0-9a-f]{64}$")

# A top-level GO is not sufficient: each detailed section must contain the
# concrete checks produced by its real probe. This prevents a hand-crafted
# one-check report from standing in for DNS, TLS, feed cadence, rights, backup,
# recovery, monitoring and public-audio evidence.
REQUIRED_SECTION_CHECKS = {
    "website_deployment": {
        "website_release_manifest_integrity",
        "website_resource_integrity",
        "public_endpoint_configuration",
        "public_config_secret_hygiene",
        "public_stream_endpoint_alignment",
        "public_api_endpoint_alignment",
        "website_source_revision_alignment",
    },
    "public_website_live": {
        "https_url_configuration",
        "public_dns_addresses",
        "https_redirect_integrity",
        "public_website_http_status",
        "public_website_content_type",
        "public_website_response_size",
        "public_website_document",
    },
    "public_live_api": {
        "public_api_http_status",
        "public_api_content_type",
        "public_api_response_size",
        "public_api_contract",
        "public_api_heartbeat_freshness",
        "public_api_on_air_state",
    },
    "public_content_feeds": {
        "public_schedule_http_status",
        "public_schedule_content_type",
        "public_schedule_contract",
        "public_malayalam_news_http_status",
        "public_malayalam_news_content_type",
        "public_malayalam_news_contract",
    },
    "operational_acceptance": {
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
    },
}


def _timestamp(value: object) -> datetime:
    if not isinstance(value, str) or not value:
        raise ValueError("acceptance timestamp is missing or invalid")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("acceptance timestamp is not valid ISO-8601") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("acceptance timestamp must include a timezone")
    return parsed.astimezone(timezone.utc)


def _gate(
    report: object,
    label: str,
    *,
    now: datetime,
    report_generated_at: datetime,
    max_age_seconds: int,
    future_skew_seconds: int,
    required_checks: set[str] | None = None,
    required_artifacts: set[str] | None = None,
) -> bool:
    if not isinstance(report, dict):
        raise ValueError(label + " section must be an object")
    checked_at = _timestamp(report.get("checked_at"))
    if checked_at > report_generated_at + timedelta(seconds=future_skew_seconds):
        raise ValueError(label + " evidence is dated after report generation")
    evidence_age = (now - checked_at).total_seconds()
    if evidence_age < -future_skew_seconds:
        raise ValueError(label + " evidence is dated too far in the future")
    if evidence_age > max_age_seconds:
        raise ValueError(label + " evidence is stale")
    skipped = report.get("skipped", False)
    if not isinstance(skipped, bool):
        raise ValueError(label + " skipped marker must be boolean")
    checks = report.get("checks")
    summary = report.get("summary")
    if not isinstance(checks, list) or not checks or not isinstance(summary, dict):
        raise ValueError(label + " checks or summary are invalid")
    names: set[str] = set()
    passed = 0
    for item in checks:
        if not isinstance(item, dict) or set(item) != {"name", "ok", "detail"}:
            raise ValueError(label + " contains an invalid check")
        name, ok, detail = item.get("name"), item.get("ok"), item.get("detail")
        if (not isinstance(name, str) or not name.strip() or name in names
                or not isinstance(ok, bool) or not isinstance(detail, str) or not detail.strip()):
            raise ValueError(label + " contains duplicate or invalid check fields")
        names.add(name)
        passed += int(ok)
    missing = (required_checks or set()) - names
    if missing:
        raise ValueError(label + " is missing required acceptance checks")
    expected = {"passed": passed, "failed": len(checks) - passed, "total": len(checks)}
    if set(summary) != set(expected):
        raise ValueError(label + " summary fields are invalid")
    for key, value in expected.items():
        actual = summary.get(key)
        if isinstance(actual, bool) or not isinstance(actual, int) or actual != value:
            raise ValueError(label + " summary contradicts its checks")
    ok = expected["failed"] == 0 and not skipped
    if report.get("ok") is not ok or report.get("decision") != ("GO" if ok else "NO_GO"):
        raise ValueError(label + " decision contradicts its checks")
    if required_artifacts is not None:
        artifacts = report.get("artifacts")
        if not isinstance(artifacts, list):
            raise ValueError(label + " artifact manifest is missing or invalid")
        artifact_names: set[str] = set()
        for artifact in artifacts:
            if not isinstance(artifact, dict) or set(artifact) != {"name", "bytes", "sha256"}:
                raise ValueError(label + " artifact manifest entry is malformed")
            name, size, digest = artifact.get("name"), artifact.get("bytes"), artifact.get("sha256")
            if (not isinstance(name, str) or not name or name in artifact_names
                    or isinstance(size, bool) or not isinstance(size, int) or size <= 0
                    or not isinstance(digest, str) or not _SHA256.fullmatch(digest)):
                raise ValueError(label + " artifact manifest entry is malformed")
            artifact_names.add(name)
        if artifact_names != required_artifacts:
            raise ValueError(label + " artifact manifest is incomplete or unexpected")
    return ok and not skipped


def validate_launch_report(
    report: object,
    *,
    now: datetime | None = None,
    max_age_seconds: int = 7200,
    future_skew_seconds: int = 60,
) -> dict:
    """Return a redacted GO/NO_GO decision for a fresh launch acceptance report."""
    if isinstance(max_age_seconds, bool) or not isinstance(max_age_seconds, int) or not 60 <= max_age_seconds <= 86400:
        raise ValueError("maximum evidence age must be between 60 and 86400 seconds")
    if isinstance(future_skew_seconds, bool) or not isinstance(future_skew_seconds, int) or not 0 <= future_skew_seconds <= 300:
        raise ValueError("future clock tolerance must be between 0 and 300 seconds")
    if not isinstance(report, dict):
        raise ValueError("launch acceptance report schema is unsupported")
    schema_version = report.get("schema_version")
    if isinstance(schema_version, bool) or not isinstance(schema_version, int) or schema_version != 2:
        raise ValueError("launch acceptance report schema is unsupported")
    generated = _timestamp(report.get("generated_at"))
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("validator clock must include a timezone")
    current = current.astimezone(timezone.utc)
    age = (current - generated).total_seconds()
    if age < -future_skew_seconds:
        raise ValueError("launch acceptance report is dated too far in the future")
    if age > max_age_seconds:
        raise ValueError("launch acceptance report is stale")

    checks = report.get("checks")
    summary = report.get("summary")
    if not isinstance(checks, list) or len(checks) != len(REQUIRED_CHECKS) or not isinstance(summary, dict):
        raise ValueError("top-level launch acceptance checks are invalid")
    observed: dict[str, bool] = {}
    for item in checks:
        if not isinstance(item, dict) or set(item) != {"name", "ok", "detail"}:
            raise ValueError("top-level launch acceptance check is malformed")
        name, ok, detail = item.get("name"), item.get("ok"), item.get("detail")
        if (not isinstance(name, str) or not name.strip()
                or not isinstance(ok, bool)
                or not isinstance(detail, str) or not detail.strip()):
            raise ValueError("top-level launch acceptance check is malformed")
        if name in observed or name not in REQUIRED_CHECKS:
            raise ValueError("top-level launch acceptance checks are unexpected or duplicated")
        observed[name] = ok
    if set(observed) != REQUIRED_CHECKS:
        raise ValueError("top-level launch acceptance checks are incomplete")
    passed = sum(observed.values())
    expected = {"passed": passed, "failed": len(REQUIRED_CHECKS) - passed, "total": len(REQUIRED_CHECKS)}
    if set(summary) != set(expected):
        raise ValueError("top-level launch acceptance summary fields are invalid")
    for key, value in expected.items():
        actual = summary.get(key)
        if isinstance(actual, bool) or not isinstance(actual, int) or actual != value:
            raise ValueError("top-level launch acceptance summary contradicts its checks")
    top_ok = passed == len(REQUIRED_CHECKS)
    if report.get("ok") is not top_ok or report.get("decision") != ("GO" if top_ok else "NO_GO"):
        raise ValueError("top-level launch decision contradicts its checks")

    website = report.get("website_deployment")
    website_ok = _gate(
        website, "website deployment", now=current, report_generated_at=generated,
        max_age_seconds=max_age_seconds, future_skew_seconds=future_skew_seconds,
        required_checks=REQUIRED_SECTION_CHECKS["website_deployment"],
    )

    live_website = report.get("public_website_live")
    live_ok = _gate(
        live_website, "live public website", now=current, report_generated_at=generated,
        max_age_seconds=max_age_seconds, future_skew_seconds=future_skew_seconds,
        required_checks=REQUIRED_SECTION_CHECKS["public_website_live"],
    )

    public_api = report.get("public_live_api")
    public_api_ok = _gate(
        public_api, "public live API", now=current, report_generated_at=generated,
        max_age_seconds=max_age_seconds, future_skew_seconds=future_skew_seconds,
        required_checks=REQUIRED_SECTION_CHECKS["public_live_api"],
    )

    public_content = report.get("public_content_feeds")
    public_content_ok = _gate(
        public_content, "public schedule and Malayalam news", now=current, report_generated_at=generated,
        max_age_seconds=max_age_seconds, future_skew_seconds=future_skew_seconds,
        required_checks=REQUIRED_SECTION_CHECKS["public_content_feeds"],
    )

    operational = report.get("operational_acceptance")
    operational_ok = _gate(
        operational, "operational acceptance", now=current, report_generated_at=generated,
        max_age_seconds=max_age_seconds, future_skew_seconds=future_skew_seconds,
        required_checks=REQUIRED_SECTION_CHECKS["operational_acceptance"],
        required_artifacts=REQUIRED_OPERATIONAL_ARTIFACTS,
    )

    detailed = {
        "deployed_website": website_ok,
        "public_website_live_reachability": live_ok,
        "public_live_api_contract": public_api_ok,
        "public_schedule_and_malayalam_news": public_content_ok,
        "full_operational_acceptance": operational_ok,
    }
    if any(observed[name] != value for name, value in detailed.items()):
        raise ValueError("top-level launch checks contradict their detailed reports")
    ok = top_ok and all(detailed.values())
    return {
        "schema_version": 1,
        "generated_at": generated.isoformat(),
        "checked_at": current.isoformat(),
        "evidence_age_seconds": max(0, int(age)),
        "maximum_age_seconds": max_age_seconds,
        "decision": "GO" if ok else "NO_GO",
        "ok": ok,
        "summary": {"passed": 1 if ok else 0, "failed": 0 if ok else 1, "total": 1},
        "checks": [{
            "name": "fresh_consistent_launch_acceptance",
            "ok": ok,
            "detail": "fresh website, live website, public API, public content and operational evidence passed"
            if ok else "launch acceptance evidence contains a NO_GO result",
        }],
        "scope": "freshness and report-consistency validation only; does not rerun probes or certify continuing health",
    }


def _open_evidence_file(path: Path) -> int:
    """Open an absolute file by walking directory descriptors without following symlinks."""
    if not path.is_absolute() or not path.name:
        raise ValueError("report path must be an absolute file path")
    directory_flag = getattr(os, "O_DIRECTORY", 0)
    nofollow_flag = getattr(os, "O_NOFOLLOW", 0)
    if not directory_flag or not nofollow_flag or not hasattr(os, "supports_dir_fd") or os.open not in os.supports_dir_fd:
        raise OSError("race-resistant evidence file opening is unavailable on this platform")
    parent_fd = os.open("/", os.O_RDONLY | directory_flag)
    try:
        for component in path.parts[1:-1]:
            next_fd = os.open(component, os.O_RDONLY | directory_flag | nofollow_flag, dir_fd=parent_fd)
            os.close(parent_fd)
            parent_fd = next_fd
        return os.open(
            path.name,
            os.O_RDONLY | nofollow_flag | getattr(os, "O_NONBLOCK", 0),
            dir_fd=parent_fd,
        )
    finally:
        os.close(parent_fd)


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict:
    """Reject duplicate keys instead of accepting JSON last-key-wins ambiguity."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("launch evidence contains a duplicate JSON object key")
        result[key] = value
    return result


def _read_report(path: Path) -> object:
    if not path.is_absolute():
        raise ValueError("report path must be absolute")
    for part in (path, *path.parents):
        if part.is_symlink():
            raise ValueError("report path must not contain symbolic links")
    descriptor = _open_evidence_file(path)
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("report must be a regular file")
        if before.st_uid != os.geteuid():
            raise ValueError("report must be owned by the current operator")
        if stat.S_IMODE(before.st_mode) & 0o077:
            raise ValueError("report must be private to the current operator (mode 0600 or stricter)")
        # A hard-linked alias can make a supposedly private evidence path refer
        # to a file also reachable elsewhere. Keep the evidence object unique.
        if before.st_nlink != 1:
            raise ValueError("report must not have additional hard links")
        if before.st_size > MAX_REPORT_BYTES:
            raise ValueError("report must be no larger than 1 MiB")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(descriptor, min(65536, MAX_REPORT_BYTES + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > MAX_REPORT_BYTES:
                raise ValueError("report exceeds the 1 MiB safety limit")
        after = os.fstat(descriptor)
        before_state = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
        after_state = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
        if before_state != after_state or total != before.st_size:
            raise ValueError("report changed while it was being read")
        raw = b"".join(chunks)
    finally:
        os.close(descriptor)
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_json_object)
    if not isinstance(value, dict):
        raise ValueError("report must contain a JSON object")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", help="absolute path to launch_acceptance.py JSON output")
    parser.add_argument("--max-age-seconds", type=int, default=7200)
    args = parser.parse_args()
    try:
        result = validate_launch_report(_read_report(Path(args.report)), max_age_seconds=args.max_age_seconds)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(json.dumps({
            "schema_version": 1, "decision": "NO_GO", "ok": False,
            "summary": {"passed": 0, "failed": 1, "total": 1},
            "checks": [{"name": "fresh_consistent_launch_acceptance", "ok": False,
                        "detail": "evidence validation failed (" + type(exc).__name__ + ")"}],
        }, indent=2), file=sys.stdout)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
