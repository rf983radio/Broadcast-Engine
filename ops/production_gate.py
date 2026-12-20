#!/usr/bin/env python3
"""Fail-closed production release gate over independently generated RF983 evidence.

This tool validates evidence; it does not create a deployment or certify uptime.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

MAX_REPORT_BYTES = 2 * 1024 * 1024


def _load(path: str | Path) -> dict[str, Any]:
    source = Path(path)
    if source.stat().st_size > MAX_REPORT_BYTES:
        raise ValueError("evidence report exceeds the 2 MiB limit")
    value = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("evidence report must contain a JSON object")
    return value


def _timestamp(value: Any, label: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"{label} timestamp is missing")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{label} timestamp is invalid") from exc
    if parsed.tzinfo is None:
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
    for item in checks:
        if isinstance(item, dict) and item.get("name") == name:
            return item
    raise ValueError(f"{name} check is missing")


def evaluate_evidence(evidence: dict[str, dict], *, now: datetime | None = None,
                      max_age_hours: float = 24, min_soak_seconds: float = 300,
                      min_listeners: int = 2,
                      min_audio_seconds: float = 20) -> dict:
    """Return a redacted go/no-go report; no source payloads or URLs are copied."""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    if (max_age_hours <= 0 or min_soak_seconds <= 0 or min_listeners < 2
            or not 1 <= min_audio_seconds <= 3600):
        raise ValueError("age, soak and audio thresholds must be positive; minimum two listeners required")
    max_age = timedelta(hours=max_age_hours)
    results: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append({"name": name, "ok": bool(ok), "detail": detail})

    host = evidence["host"]
    host_ok = host.get("ok") is True
    try:
        _fresh(host.get("generated_at"), "host acceptance", current, max_age)
        public = _check(host, "public_stream")
        if public.get("ok") is not True:
            host_ok = False
        if host.get("ok") is not True:
            host_ok = False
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
        duration = float(soak.get("duration_seconds", 0))
        soak_ok = soak.get("ok") is True and int(soak.get("bytes_received", 0)) > 0 and duration >= min_soak_seconds
        add("continuous_stream_soak", soak_ok, "continuous byte delivery met the configured duration" if soak_ok else "stream soak failed, received no bytes, or was shorter than required")
    except (TypeError, ValueError, OverflowError):
        add("continuous_stream_soak", False, "stream soak metrics are invalid")

    listeners = evidence["listeners"]
    try:
        _fresh(listeners.get("generated_at"), "listener smoke test", current, max_age)
        attempted = int(listeners.get("attempted_listeners", 0))
        succeeded = int(listeners.get("successful_listeners", 0))
        listener_ok = listeners.get("ok") is True and attempted >= min_listeners and succeeded == attempted
        add("concurrent_listener_smoke", listener_ok, f"{succeeded}/{attempted} listener probes succeeded" if listener_ok else "listener smoke test failed or did not meet the minimum sample size")
    except (TypeError, ValueError, OverflowError):
        add("concurrent_listener_smoke", False, "listener metrics are invalid")

    media = evidence["media"]
    try:
        _fresh(media.get("generated_at"), "media decode audit", current, max_age)
        total = int(media.get("total", 0))
        passed = int(media.get("passed", 0))
        failed = int(media.get("failed", 0))
        media_ok = total > 0 and passed == total and failed == 0
        add("media_decode_audit", media_ok, f"{passed}/{total} media files decoded successfully" if media_ok else "media library is empty or one or more files failed decode audit")
    except (TypeError, ValueError, OverflowError):
        add("media_decode_audit", False, "media audit counts are invalid")

    audio = evidence.get("audio", {})
    try:
        _fresh(audio.get("checked_at"), "public audio decode", current, max_age)
        requested = float(audio.get("duration_requested_seconds", 0))
        decoded = float(audio.get("duration_decoded_seconds", 0))
        audio_ok = (
            audio.get("ok") is True
            and audio.get("audio_decoded") is True
            and math.isfinite(requested) and math.isfinite(decoded)
            and min_audio_seconds <= requested <= 3600
            and decoded >= requested * 0.90
        )
        add("public_audio_decode", audio_ok,
            f"{decoded:.1f}/{requested:.1f} seconds decoded" if audio_ok
            else "fresh FFmpeg audio decode evidence is missing, failed, or below the required sample duration")
    except (TypeError, ValueError, OverflowError):
        add("public_audio_decode", False, "public audio decode evidence is invalid")

    audio = evidence["audio"]
    try:
        _fresh(audio.get("checked_at"), "public audio decode", current, max_age)
        requested = _finite_number(audio.get("duration_requested_seconds"), "audio requested duration", positive=True)
        decoded = _finite_number(audio.get("duration_decoded_seconds"), "audio decoded duration")
        audio_ok = (
            audio.get("ok") is True
            and audio.get("audio_decoded") is True
            and min_audio_seconds <= requested <= 3600
            and decoded >= requested * 0.90
        )
        add("public_audio_decode", audio_ok,
            f"{decoded:.1f}/{requested:.1f} seconds decoded" if audio_ok
            else "fresh FFmpeg audio decode evidence is missing, failed, or below the required sample duration")
    except (TypeError, ValueError, OverflowError):
        add("public_audio_decode", False, "public audio decode evidence is invalid")

    ok = all(item["ok"] for item in results)
    return {
        "schema_version": 2,
        "decision": "GO" if ok else "NO_GO",
        "ok": ok,
        "generated_at": current.astimezone(timezone.utc).isoformat(),
        "thresholds": {"max_evidence_age_hours": max_age_hours,
                       "minimum_stream_soak_seconds": min_soak_seconds,
                       "minimum_concurrent_listeners": min_listeners,
                       "minimum_decoded_audio_seconds": min_audio_seconds},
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
    parser.add_argument("--audio-report", required=True, help="fresh report from ops/audio_stream_probe.py")
    parser.add_argument("--min-audio-seconds", type=float, default=20)
    parser.add_argument("--audio-report", required=True, help="fresh report from ops/audio_stream_probe.py")
    parser.add_argument("--min-audio-seconds", type=float, default=20)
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
            "audio": _load(args.audio_report),
            "audio": _load(args.audio_report),
        }
        result = evaluate_evidence(evidence, max_age_hours=args.max_age_hours,
                                   min_soak_seconds=args.min_soak_seconds,
                                   min_listeners=args.min_listeners,
                                   min_audio_seconds=args.min_audio_seconds)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"NO_GO: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    rendered = json.dumps(result, ensure_ascii=False, indent=2)
    print(rendered)
    if args.report:
        target = Path(args.report)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(rendered + "\n", encoding="utf-8")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())