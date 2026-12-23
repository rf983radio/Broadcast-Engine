#!/usr/bin/env python3
"""Fail-closed production release gate over independently generated RF983 evidence.

This tool validates evidence; it does not create a deployment or certify uptime.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import secrets
import stat
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any

MAX_REPORT_BYTES = 2 * 1024 * 1024
_REQUIRED_EVIDENCE = ("host", "monitor", "soak", "listeners", "media", "rights", "audio", "content_governance", "part5")


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject duplicate object keys at every JSON nesting level."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON object key: {key}")
        result[key] = value
    return result


def _load(path: str | Path) -> dict[str, Any]:
    """Read one bounded regular evidence file without following symlinks."""
    source = Path(path)
    if not source.is_absolute():
        raise ValueError("evidence report path must be absolute")
    for component in (source, *source.parents):
        try:
            if component.is_symlink():
                raise PermissionError("evidence report path must not contain symbolic links")
        except PermissionError:
            raise
        except OSError as exc:
            raise PermissionError("evidence report path components could not be inspected") from exc
    directory_flag = getattr(os, "O_DIRECTORY", 0)
    nofollow_flag = getattr(os, "O_NOFOLLOW", 0)
    if not directory_flag or not nofollow_flag or os.open not in os.supports_dir_fd:
        raise OSError("race-resistant evidence file opening is unavailable on this platform")
    parent_fd = os.open("/", os.O_RDONLY | directory_flag)
    try:
        for component in source.parts[1:-1]:
            next_fd = os.open(component, os.O_RDONLY | directory_flag | nofollow_flag, dir_fd=parent_fd)
            os.close(parent_fd)
            parent_fd = next_fd
        descriptor = os.open(
            source.name,
            os.O_RDONLY | nofollow_flag | getattr(os, "O_NONBLOCK", 0),
            dir_fd=parent_fd,
        )
    finally:
        os.close(parent_fd)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("evidence report must be a regular file")
        if info.st_size > MAX_REPORT_BYTES:
            raise ValueError("evidence report exceeds the 2 MiB limit")
        chunks: list[bytes] = []
        remaining = MAX_REPORT_BYTES + 1
        while remaining:
            chunk = os.read(descriptor, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
        if len(raw) > MAX_REPORT_BYTES:
            raise ValueError("evidence report exceeds the 2 MiB limit")
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_reject_duplicate_json_keys)
    finally:
        os.close(descriptor)
    if not isinstance(value, dict):
        raise ValueError("evidence report must contain a JSON object")
    return value



def _write_private_report(path: str | Path, content: str) -> None:
    """Atomically write a redacted decision into an owner-only directory."""
    target = Path(path)
    if not target.is_absolute() or ".." in target.parts or not target.name:
        raise ValueError("decision report path must be absolute and contain no parent traversal")
    directory_flag = getattr(os, "O_DIRECTORY", 0)
    nofollow_flag = getattr(os, "O_NOFOLLOW", 0)
    if not directory_flag or not nofollow_flag or os.open not in os.supports_dir_fd:
        raise OSError("race-resistant decision report writing is unavailable on this platform")

    parent_fd = os.open("/", os.O_RDONLY | directory_flag)
    temporary_name = ""
    descriptor = None
    try:
        for component in target.parts[1:-1]:
            next_fd = os.open(component, os.O_RDONLY | directory_flag | nofollow_flag, dir_fd=parent_fd)
            os.close(parent_fd)
            parent_fd = next_fd
        parent_info = os.fstat(parent_fd)
        if not stat.S_ISDIR(parent_info.st_mode):
            raise ValueError("decision report parent must be a directory")
        if parent_info.st_uid != os.geteuid() or stat.S_IMODE(parent_info.st_mode) & 0o077:
            raise PermissionError("decision report directory must be owned by the current user and private")
        try:
            existing = os.stat(target.name, dir_fd=parent_fd, follow_symlinks=False)
        except FileNotFoundError:
            existing = None
        if existing is not None and (
            not stat.S_ISREG(existing.st_mode) or existing.st_nlink != 1
            or existing.st_uid != os.geteuid() or stat.S_IMODE(existing.st_mode) & 0o077
        ):
            raise PermissionError("existing decision report must be a private single-link regular file")

        temporary_name = f".{target.name}.{secrets.token_hex(8)}.tmp"
        descriptor = os.open(
            temporary_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow_flag,
            0o600, dir_fd=parent_fd,
        )
        view = memoryview((content + "\\n").encode("utf-8"))
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise OSError("decision report write made no progress")
            view = view[written:]
        os.fsync(descriptor)
        os.close(descriptor)
        descriptor = None
        os.replace(temporary_name, target.name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
        temporary_name = ""
        os.fsync(parent_fd)
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if temporary_name:
            try:
                os.unlink(temporary_name, dir_fd=parent_fd)
            except FileNotFoundError:
                pass
        os.close(parent_fd)


def _timestamp(value: Any, label: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"{label} timestamp is missing")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{label} timestamp is invalid") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{label} timestamp must include a timezone")
    return parsed.astimezone(timezone.utc)


def _fresh(value: Any, label: str, now: datetime, max_age: timedelta) -> None:
    stamp = _timestamp(value, label)
    age = now - stamp
    if age < timedelta(seconds=-60):
        raise ValueError(f"{label} evidence is dated in the future")
    if age > max_age:
        raise ValueError(f"{label} evidence is stale")


def _check(report: dict, name: str) -> dict:
    checks = report.get("checks")
    if not isinstance(checks, list):
        raise ValueError(f"{name} report has no checks list")
    matches = [item for item in checks if isinstance(item, dict) and item.get("name") == name]
    if len(matches) != 1:
        raise ValueError(f"{name} check must appear exactly once")
    return matches[0]


def _finite_number(value: Any, label: str, *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number")
    number = float(value)
    if not math.isfinite(number) or (positive and number <= 0):
        raise ValueError(f"{label} must be a finite positive number" if positive
                         else f"{label} must be finite")
    return number


def _count(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label} must be a non-negative integer")
    return value


def _audio_media_type(value: Any) -> bool:
    """Accept only normalized audio subtypes or documented application audio types."""
    if not isinstance(value, str) or value != value.strip().lower():
        return False
    if value in {"application/ogg", "application/x-ogg"}:
        return True
    return re.fullmatch(r"audio/[a-z0-9][a-z0-9.+_-]*", value) is not None


def _safe_catalogue_path(value: Any) -> bool:
    """Accept only canonical, relative POSIX media paths without traversal."""
    if (not isinstance(value, str) or not value or value != value.strip()
            or "\\" in value or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        return False
    path = PurePosixPath(value)
    return (
        not path.is_absolute()
        and path.as_posix() == value
        and all(part not in ("", ".", "..") for part in value.split("/"))
    )


def _catalogue_identities(items: Any, *, source: str, id_field: str) -> dict[tuple[str, str], str]:
    """Validate a complete, duplicate-free identity-to-media-path inventory."""
    if not isinstance(items, list) or not items:
        raise ValueError(f"{source} checked_assets must be a non-empty list")
    identities: dict[tuple[str, str], str] = {}
    paths: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError(f"{source} checked_assets contains a malformed entry")
        kind = item.get("kind")
        # Rights audit names the SQLite tables (track/new); governance names
        # the editorial categories (music/news). Normalize both to one contract.
        kind = {"track": "music", "new": "news"}.get(kind, kind)
        identifier = item.get(id_field)
        if kind not in {"music", "news"}:
            raise ValueError(f"{source} checked_assets contains an unknown content kind")
        if (isinstance(identifier, bool)
                or not isinstance(identifier, (str, int))
                or not str(identifier).strip()):
            raise ValueError(f"{source} checked_assets contains an invalid asset identity")
        identity = (kind, str(identifier))
        if identity in identities:
            raise ValueError(f"{source} checked_assets contains duplicate asset identities")
        path = item.get("path")
        if not _safe_catalogue_path(path):
            raise ValueError(f"{source} checked_assets contains an invalid or unsafe media path")
        if path in paths:
            raise ValueError(f"{source} checked_assets contains duplicate media paths")
        identities[identity] = path
        paths.add(path)
    return identities


def evaluate_evidence(evidence: dict[str, dict], *, now: datetime | None = None,
                      max_age_hours: float = 24, min_soak_seconds: float = 300,
                      min_listeners: int = 2, min_audio_seconds: float = 20,
                      max_silence_seconds: float = 3.0,
                      required_territory: str = "IN") -> dict:
    """Return a redacted go/no-go report; no source payloads or URLs are copied."""
    if not isinstance(evidence, dict) or any(key not in evidence for key in _REQUIRED_EVIDENCE):
        raise ValueError("all nine evidence reports (host, monitor, soak, listeners, media, rights, audio, content governance, Part 5 provenance) are required")
    for key in _REQUIRED_EVIDENCE:
        if not isinstance(evidence[key], dict):
            raise ValueError(f"{key} evidence must be a JSON object")

    current = now or datetime.now(timezone.utc)
    if not isinstance(current, datetime) or current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    current = current.astimezone(timezone.utc)
    if not isinstance(required_territory, str) or not re.fullmatch(r"[A-Z]{2}", required_territory):
        raise ValueError("required_territory must be a two-letter uppercase country code")
    max_age_hours = _finite_number(max_age_hours, "max_age_hours", positive=True)
    min_soak_seconds = _finite_number(min_soak_seconds, "min_soak_seconds", positive=True)
    if max_age_hours > 720:
        raise ValueError("max_age_hours cannot exceed 720 (30 days)")
    if min_soak_seconds > 604800:
        raise ValueError("min_soak_seconds cannot exceed 604800 (7 days)")
    min_audio_seconds = _finite_number(min_audio_seconds, "min_audio_seconds", positive=True)
    if min_audio_seconds > 86400:
        raise ValueError("min_audio_seconds cannot exceed 86400 (24 hours)")
    max_silence_seconds = _finite_number(max_silence_seconds, "max_silence_seconds", positive=True)
    if not 0.5 <= max_silence_seconds <= 120:
        raise ValueError("max_silence_seconds must be between 0.5 and 120")
    if isinstance(min_listeners, bool) or not isinstance(min_listeners, int) or not 2 <= min_listeners <= 100:
        raise ValueError("min_listeners must be an integer from two to 100")
    max_age = timedelta(hours=max_age_hours)
    results: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append({"name": name, "ok": bool(ok), "detail": detail})

    host = evidence["host"]
    host_ok = host.get("ok") is True
    try:
        _fresh(host.get("generated_at"), "host acceptance", current, max_age)
        public = _check(host, "public_stream")
        host_ok = host_ok and public.get("ok") is True
        add("host_acceptance", host_ok, "fresh host checks and public listener check passed" if host_ok else "host acceptance or public listener check failed")
    except (ValueError, TypeError) as exc:
        add("host_acceptance", False, str(exc))

    monitor = evidence["monitor"]
    monitor_ok = monitor.get("ok") is True and monitor.get("status") == "healthy"
    try:
        _fresh(monitor.get("checked_at"), "independent monitor", current, max_age)
        monitor_checks = monitor.get("checks")
        if not isinstance(monitor_checks, list) or not monitor_checks or not all(
            isinstance(item, dict) and item.get("ok") is True for item in monitor_checks
        ):
            monitor_ok = False
        add("independent_monitor", monitor_ok, "fresh monitor confirms every listener-path check" if monitor_ok else "monitor is degraded or one or more checks failed")
    except (ValueError, TypeError) as exc:
        add("independent_monitor", False, str(exc))

    soak = evidence["soak"]
    try:
        _fresh(soak.get("generated_at"), "stream soak", current, max_age)
        duration = _finite_number(soak.get("duration_seconds"), "stream soak duration")
        received = _count(soak.get("bytes_received"), "stream bytes_received")
        status = _count(soak.get("http_status"), "stream HTTP status")
        connections = _count(soak.get("connections"), "stream connection count")
        reads = _count(soak.get("read_operations"), "stream read operations")
        content_type = soak.get("content_type")
        if not isinstance(content_type, str) or not content_type or content_type != content_type.strip().lower():
            raise ValueError("stream content_type must be a normalized media type")
        audio_type_ok = _audio_media_type(content_type)
        soak_ok = (
            soak.get("ok") is True and 200 <= status < 300 and audio_type_ok
            and received > 0 and reads > 0 and connections == 1
            and duration >= min_soak_seconds
        )
        add(
            "continuous_stream_soak", soak_ok,
            "one continuous HTTPS audio-media response delivered bytes for the configured duration"
            if soak_ok else
            "stream soak lacks a successful audio response, one-connection continuity, bytes, or the required duration",
        )
    except (TypeError, ValueError, OverflowError):
        add("continuous_stream_soak", False, "stream soak metrics or timestamp are invalid")

    listeners = evidence["listeners"]
    try:
        _fresh(listeners.get("generated_at"), "listener smoke test", current, max_age)
        attempted = _count(listeners.get("attempted_listeners"), "attempted_listeners")
        succeeded = _count(listeners.get("successful_listeners"), "successful_listeners")
        content_types = listeners.get("content_types")
        valid_audio_types = (
            isinstance(content_types, list)
            and bool(content_types)
            and all(_audio_media_type(value) for value in content_types)
            and len(content_types) == len(set(content_types))
        )
        listener_ok = (
            listeners.get("ok") is True
            and attempted >= min_listeners
            and succeeded == attempted
            and valid_audio_types
        )
        add(
            "concurrent_listener_smoke",
            listener_ok,
            f"{succeeded}/{attempted} listener probes succeeded with audio media types"
            if listener_ok else
            "listener smoke test failed, lacks valid audio media-type evidence, or did not meet the minimum sample size",
        )
    except (TypeError, ValueError, OverflowError):
        add("concurrent_listener_smoke", False, "listener metrics or timestamp are invalid")

    media = evidence["media"]
    try:
        _fresh(media.get("generated_at"), "media decode audit", current, max_age)
        total = _count(media.get("total"), "media total")
        passed = _count(media.get("passed"), "media passed")
        failed = _count(media.get("failed"), "media failed")
        counts_consistent = passed <= total and passed + failed == total
        media_ok = total > 0 and counts_consistent and passed == total and failed == 0
        add(
            "media_decode_audit",
            media_ok,
            f"{passed}/{total} media files decoded successfully"
            if media_ok
            else "media library is empty, media counts are inconsistent, or one or more files failed decode audit",
        )
    except (TypeError, ValueError, OverflowError):
        add("media_decode_audit", False, "media audit counts or timestamp are invalid")

    rights = evidence["rights"]
    rights_identities: dict[tuple[str, str], str] | None = None
    try:
        _fresh(rights.get("generated_at"), "broadcast rights audit", current, max_age)
        territory = rights.get("territory")
        summary = rights.get("summary")
        if not isinstance(summary, dict):
            raise ValueError("rights summary is invalid")
        enabled = _count(summary.get("enabled_assets"), "rights enabled_assets")
        covered = _count(summary.get("assets_with_rights_records"), "rights assets_with_rights_records")
        errors = _count(summary.get("errors"), "rights errors")
        findings = rights.get("findings")
        if not isinstance(findings, list):
            raise ValueError("rights findings must be a list")
        no_error_findings = all(
            isinstance(item, dict) and item.get("severity") != "error"
            for item in findings
        )
        rights_identities = _catalogue_identities(
            rights.get("checked_assets"), source="rights", id_field="id"
        )
        rights_ok = (
            type(rights.get("schema_version")) is int
            and rights.get("schema_version") == 1
            and rights.get("ok") is True
            and territory == required_territory
            and enabled > 0
            and covered == enabled
            and errors == 0
            and no_error_findings
            and len(rights_identities) == enabled
        )
        add("broadcast_rights_clearance", rights_ok,
            f"{covered}/{enabled} enabled catalogue assets have current {required_territory} broadcast-rights records"
            if rights_ok else
            "broadcast-rights audit is stale, incomplete, for the wrong territory, or contains unresolved rights errors")
    except (TypeError, ValueError, OverflowError):
        add("broadcast_rights_clearance", False, "broadcast-rights evidence or summary is invalid")

    audio = evidence["audio"]
    try:
        _fresh(audio.get("checked_at"), "public audio decode", current, max_age)
        requested = _finite_number(audio.get("duration_requested_seconds"), "audio requested duration", positive=True)
        decoded = _finite_number(audio.get("duration_decoded_seconds"), "audio decoded duration")
        silence_total = _finite_number(audio.get("silence_seconds"), "audio silence_seconds")
        longest_silence = _finite_number(audio.get("max_silence_seconds"), "audio max_silence_seconds")
        reported_limit = _finite_number(audio.get("silence_limit_seconds"), "audio silence_limit_seconds", positive=True)
        silence_intervals = _count(audio.get("silence_intervals"), "audio silence_intervals")
        silence_ok = (
            audio.get("silence_checked") is True
            and 0 <= silence_total <= requested
            and 0 <= longest_silence <= requested
            and longest_silence <= silence_total
            and (silence_intervals > 0 or silence_total == 0)
            and (silence_intervals == 0 or silence_total > 0)
            and reported_limit <= max_silence_seconds
            and longest_silence <= min(reported_limit, max_silence_seconds)
        )
        audio_ok = (
            audio.get("ok") is True
            and audio.get("audio_decoded") is True
            and min_audio_seconds <= requested <= 86400
            and decoded >= requested * 0.90
            and silence_ok
        )
        add("public_audio_decode", audio_ok,
            f"{decoded:.1f}/{requested:.1f} seconds decoded; longest silence {longest_silence:.1f}s"
            if audio_ok else
            "fresh FFmpeg decode or continuous-silence evidence is missing, failed, or outside the required limits")
    except (TypeError, ValueError, OverflowError):
        add("public_audio_decode", False, "public audio decode evidence is invalid")

    governance = evidence["content_governance"]
    try:
        _fresh(governance.get("checked_at"), "content governance audit", current, max_age)
        checked = _count(governance.get("checked"), "content governance checked")
        failures = governance.get("failures")
        governance_identities = _catalogue_identities(
            governance.get("checked_assets"), source="content governance",
            id_field="asset_id",
        )
        inventory_matches = (
            rights_identities is not None
            and governance_identities == rights_identities
        )
        governance_ok = (
            governance.get("ok") is True
            and governance.get("territory") == required_territory
            and checked > 0
            and failures == []
            and len(governance_identities) == checked
            and inventory_matches
        )
        add("content_governance_clearance", governance_ok,
            f"{checked} enabled catalogue assets passed content governance"
            if governance_ok else
            "content governance audit is incomplete, stale, for the wrong territory, has duplicate identities, or does not match the rights-audited asset paths")
    except (TypeError, ValueError, OverflowError):
        add("content_governance_clearance", False, "content governance evidence or summary is invalid")

    part5 = evidence["part5"]
    try:
        _fresh(part5.get("checked_at"), "Part 5 evidence provenance", current, max_age)
        part5_checks = part5.get("checks")
        required_part5_checks = {
            "runtime_media_rights_gate", "runtime_content_governance_gate",
            "runtime_media_probe_gate", "runtime_registry_path", "runtime_media_root",
            "runtime_territory", "station_media_rights_audit",
            "part5_catalogue_preflight", "content_evidence_provenance",
            "rights_news_expiry_watch",
        }
        part5_ok = (
            part5.get("ok") is True
            and part5.get("part5_ready") is True
            and part5.get("broadcast_authorized") is False
            and part5.get("decision") == "PART5_CHECKS_PASSED_REQUIRES_WHOLE_PROJECT_APPROVAL"
            and part5.get("territory") == required_territory
            and isinstance(part5_checks, dict)
            and set(part5_checks) == required_part5_checks
            and all(isinstance(item, dict) and item.get("ok") is True
                    for item in part5_checks.values())
            and part5_checks["content_evidence_provenance"].get("ok") is True
        )
        add(
            "part5_content_evidence_clearance",
            part5_ok,
            "fresh Part 5 rights, catalogue, source-permission and evidence-provenance checks passed"
            if part5_ok else
            "Part 5 evidence is stale, incomplete, for the wrong territory, authorizes broadcast, or contains a failed provenance/governance check",
        )
    except (TypeError, ValueError, OverflowError):
        add("part5_content_evidence_clearance", False, "Part 5 evidence-provenance report is invalid")

    ok = all(item["ok"] for item in results)
    return {
        "schema_version": 3,
        "decision": "GO" if ok else "NO_GO",
        "ok": ok,
        "generated_at": current.isoformat(),
        "thresholds": {"max_evidence_age_hours": max_age_hours,
                       "minimum_stream_soak_seconds": min_soak_seconds,
                       "minimum_concurrent_listeners": min_listeners,
                       "minimum_decoded_audio_seconds": min_audio_seconds,
                       "maximum_continuous_silence_seconds": max_silence_seconds},
        "checks": results,
        "limitations": [
            "A listener smoke test is not a capacity certification.",
            "The decoded audio sample proves only a bounded listener-path sample, not the full programme or future uptime.",
            "A GO decision applies only to the supplied evidence and does not prove future uptime or zero-cost hosting.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host-report", required=True)
    parser.add_argument("--monitor-report", required=True)
    parser.add_argument("--soak-report", required=True)
    parser.add_argument("--listener-report", required=True)
    parser.add_argument("--media-report", required=True)
    parser.add_argument("--rights-report", required=True, help="fresh report from ops/media_rights.py")
    parser.add_argument("--rights-territory", default="IN", help="required broadcast territory (ISO 3166-1 alpha-2)")
    parser.add_argument("--audio-report", required=True, help="fresh report from ops/audio_stream_probe.py")
    parser.add_argument("--content-governance-report", required=True, help="fresh full-catalogue report from ops/content_governance_preflight.py")
    parser.add_argument("--part5-report", required=True, help="fresh complete Part 5 readiness and source-evidence provenance report")
    parser.add_argument("--min-audio-seconds", type=float, default=20)
    parser.add_argument("--max-silence-seconds", type=float,
                        default=float(os.environ.get("RF983_WATCHDOG_MAX_SILENCE_SECONDS", "3")))
    parser.add_argument("--max-age-hours", type=float, default=24)
    parser.add_argument("--min-soak-seconds", type=float, default=300)
    parser.add_argument("--min-listeners", type=int, default=2)
    parser.add_argument("--report", help="optional path for the redacted decision report")
    args = parser.parse_args()
    try:
        evidence = {
            "host": _load(args.host_report),
            "monitor": _load(args.monitor_report),
            "soak": _load(args.soak_report),
            "listeners": _load(args.listener_report),
            "media": _load(args.media_report),
            "rights": _load(args.rights_report),
            "audio": _load(args.audio_report),
            "content_governance": _load(args.content_governance_report),
            "part5": _load(args.part5_report),
        }
        result = evaluate_evidence(evidence, max_age_hours=args.max_age_hours,
                                   min_soak_seconds=args.min_soak_seconds,
                                   min_listeners=args.min_listeners,
                                   min_audio_seconds=args.min_audio_seconds,
                                   max_silence_seconds=args.max_silence_seconds,
                                   required_territory=args.rights_territory)
    except (OSError, ValueError, json.JSONDecodeError, OverflowError) as exc:
        print(f"NO_GO: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    rendered = json.dumps(result, ensure_ascii=False, indent=2)
    if args.report:
        try:
            _write_private_report(args.report, rendered)
        except (OSError, ValueError) as exc:
            print(f"NO_GO: decision report could not be written safely: {type(exc).__name__}", file=sys.stderr)
            return 2
    print(rendered)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
