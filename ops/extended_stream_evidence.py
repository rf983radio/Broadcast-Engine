#!/usr/bin/env python3
"""Validate long-soak, concurrent-listener and decoded-audio evidence."""
from __future__ import annotations
import argparse, json, math, re, sys
from datetime import datetime, timezone
from pathlib import Path

OPS = Path(__file__).resolve().parent
if str(OPS) not in sys.path:
    sys.path.insert(0, str(OPS))
from launch_day_gate import _read_report
from stream_identity import endpoint_fingerprint

DEFAULT_MINIMUM_DURATION_SECONDS = 86400
DEFAULT_MINIMUM_LISTENERS = 5
DEFAULT_MAX_AGE_SECONDS = 7200
MAX_FUTURE_SKEW_SECONDS = 60


def _timestamp(report, field, label):
    value = report.get(field)
    if not isinstance(value, str) or not value:
        raise ValueError(label + " timestamp is missing")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(label + " timestamp is invalid") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(label + " timestamp must include a timezone")
    return parsed.astimezone(timezone.utc)


def _fresh(report, field, label, now, max_age):
    stamp = _timestamp(report, field, label)
    age = (now - stamp).total_seconds()
    if age < -MAX_FUTURE_SKEW_SECONDS:
        raise ValueError(label + " evidence is future-dated")
    if age > max_age:
        raise ValueError(label + " evidence is stale")
    return stamp


def validate_extended_evidence(soak, listeners, audio, *, now=None,
        minimum_duration_seconds=DEFAULT_MINIMUM_DURATION_SECONDS,
        minimum_listeners=DEFAULT_MINIMUM_LISTENERS,
        max_age_seconds=DEFAULT_MAX_AGE_SECONDS,
        maximum_silence_seconds=3.0):
    """Return a redacted decision; malformed, failed or stale reports fail closed."""
    for value, label, low, high in (
        (minimum_duration_seconds, "minimum duration", 60, 86400),
        (minimum_listeners, "minimum listeners", 1, 100),
        (max_age_seconds, "maximum evidence age", 60, 86400)):
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise ValueError(label + " is outside the permitted range")
    if (isinstance(maximum_silence_seconds, bool)
            or not isinstance(maximum_silence_seconds, (int, float))
            or maximum_silence_seconds != maximum_silence_seconds
            or not 0.5 <= maximum_silence_seconds <= 120):
        raise ValueError("maximum silence threshold is outside the permitted range")
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("validator clock must include a timezone")
    current = current.astimezone(timezone.utc)
    if any(not isinstance(item, dict) for item in (soak, listeners, audio)):
        raise ValueError("all three evidence reports must be JSON objects")

    # A GO must describe one identical public listener endpoint across all
    # three independent producers. The fingerprint reveals no raw URL.
    fingerprints = [
        soak.get("endpoint_fingerprint"),
        listeners.get("endpoint_fingerprint"),
        audio.get("endpoint_fingerprint"),
    ]
    if any(not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None
           for value in fingerprints):
        raise ValueError("all reports must contain a valid endpoint fingerprint")
    if len(set(fingerprints)) != 1:
        raise ValueError("stream evidence reports do not identify the same endpoint")

    soak_at = _fresh(soak, "generated_at", "stream soak", current, max_age_seconds)
    listener_at = _fresh(listeners, "generated_at", "listener smoke", current, max_age_seconds)
    audio_at = _fresh(audio, "checked_at", "audio decode", current, max_age_seconds)

    duration = soak.get("duration_seconds")
    soak_connections = soak.get("connections")
    soak_ok = (soak.get("ok") is True
        and isinstance(duration, (int, float)) and not isinstance(duration, bool)
        and math.isfinite(duration) and duration >= minimum_duration_seconds
        and isinstance(soak_connections, int) and not isinstance(soak_connections, bool)
        and soak_connections == 1 and soak.get("audio_decoded") is False)

    attempted, successful, failed = (listeners.get("attempted_listeners"),
        listeners.get("successful_listeners"), listeners.get("failed_listeners"))
    listener_ok = (listeners.get("ok") is True
        and all(isinstance(v, int) and not isinstance(v, bool)
                for v in (attempted, successful, failed))
        and attempted >= minimum_listeners and successful == attempted and failed == 0
        and isinstance(listeners.get("connections_opened"), int)
        and not isinstance(listeners.get("connections_opened"), bool)
        and listeners.get("connections_opened") == attempted
        and listeners.get("audio_decoded") is False
        and listeners.get("capacity_certified") is False)

    decoded, requested, silence = (audio.get("duration_decoded_seconds"),
        audio.get("duration_requested_seconds"), audio.get("max_silence_seconds"))
    audio_ok = (audio.get("ok") is True and audio.get("audio_decoded") is True
        and audio.get("silence_checked") is True
        and isinstance(decoded, (int, float)) and not isinstance(decoded, bool)
        and isinstance(requested, (int, float)) and not isinstance(requested, bool)
        and math.isfinite(requested) and math.isfinite(decoded)
        and requested >= minimum_duration_seconds
        and decoded >= minimum_duration_seconds * 0.90
        and decoded >= requested
        and isinstance(silence, (int, float)) and not isinstance(silence, bool)
        and math.isfinite(silence) and silence <= maximum_silence_seconds
        and isinstance(audio.get("connections"), int)
        and not isinstance(audio.get("connections"), bool)
        and audio.get("connections") == 1)

    checks = [
        {"name": "continuous_stream_soak", "ok": soak_ok,
         "detail": "single HTTPS connection sustained for the required duration" if soak_ok
         else "stream soak is failed, short, or not the expected single connection"},
        {"name": "concurrent_listener_smoke", "ok": listener_ok,
         "detail": "all required concurrent listeners received audio bytes" if listener_ok
         else "listener evidence is failed, incomplete, or below the required count"},
        {"name": "continuous_audio_decode", "ok": audio_ok,
         "detail": "FFmpeg decoded the required duration within the silence threshold" if audio_ok
         else "decoded-audio evidence is failed, short, or exceeds the silence threshold"}]
    ok = all(item["ok"] for item in checks)
    return {"schema_version": 1, "generated_at": current.isoformat(),
        "decision": "GO" if ok else "NO_GO", "ok": ok,
        "summary": {"passed": sum(item["ok"] for item in checks),
            "failed": sum(not item["ok"] for item in checks), "total": 3},
        "checks": checks,
        "endpoint_fingerprint": fingerprints[0],
        "evidence_timestamps": {"stream_soak": soak_at.isoformat(),
            "listener_smoke": listener_at.isoformat(), "audio_decode": audio_at.isoformat()},
        "policy": {"minimum_duration_seconds": minimum_duration_seconds,
            "minimum_listeners": minimum_listeners,
            "maximum_evidence_age_seconds": max_age_seconds,
            "maximum_silence_seconds": maximum_silence_seconds},
        "scope": "evidence validation only; does not rerun probes, prove endpoint identity, certify capacity, establish legal clearance, or authorize broadcast"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--soak-report", required=True)
    parser.add_argument("--listener-report", required=True)
    parser.add_argument("--audio-report", required=True)
    parser.add_argument("--minimum-duration-seconds", type=int, default=DEFAULT_MINIMUM_DURATION_SECONDS)
    parser.add_argument("--minimum-listeners", type=int, default=DEFAULT_MINIMUM_LISTENERS)
    parser.add_argument("--max-age-seconds", type=int, default=DEFAULT_MAX_AGE_SECONDS)
    parser.add_argument("--maximum-silence-seconds", type=float, default=3.0)
    args = parser.parse_args()
    try:
        result = validate_extended_evidence(_read_report(Path(args.soak_report)),
            _read_report(Path(args.listener_report)), _read_report(Path(args.audio_report)),
            minimum_duration_seconds=args.minimum_duration_seconds,
            minimum_listeners=args.minimum_listeners, max_age_seconds=args.max_age_seconds,
            maximum_silence_seconds=args.maximum_silence_seconds)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        result = {"schema_version": 1, "decision": "NO_GO", "ok": False,
            "summary": {"passed": 0, "failed": 1, "total": 1},
            "checks": [{"name": "extended_stream_evidence", "ok": False,
                "detail": "evidence validation failed (" + type(exc).__name__ + ")"}],
            "scope": "evidence validation only"}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
