import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from extended_stream_evidence import validate_extended_evidence
from stream_identity import endpoint_fingerprint

NOW = datetime(2026, 12, 26, 18, 0, tzinfo=timezone.utc)


def reports():
    stamp = (NOW - timedelta(minutes=5)).isoformat()
    fingerprint = "a" * 64
    return (
        {"generated_at": stamp, "endpoint_fingerprint": fingerprint, "ok": True, "duration_seconds": 86420,
         "connections": 1, "audio_decoded": False},
        {"generated_at": stamp, "endpoint_fingerprint": fingerprint, "ok": True, "attempted_listeners": 5,
         "successful_listeners": 5, "failed_listeners": 0,
         "connections_opened": 5, "audio_decoded": False, "capacity_certified": False},
        {"checked_at": stamp, "endpoint_fingerprint": fingerprint, "ok": True, "duration_requested_seconds": 86400,
         "duration_decoded_seconds": 86400, "audio_decoded": True,
         "silence_checked": True, "max_silence_seconds": 0.2, "connections": 1})


class ExtendedStreamEvidenceTests(unittest.TestCase):
    def test_complete_fresh_24_hour_evidence_passes(self):
        result = validate_extended_evidence(*reports(), now=NOW)
        self.assertEqual(result["decision"], "GO")
        self.assertEqual(result["summary"], {"passed": 3, "failed": 0, "total": 3})

    def test_mismatched_endpoint_fingerprints_fail_closed(self):
        soak, listeners, audio = reports()
        audio["endpoint_fingerprint"] = "b" * 64
        with self.assertRaisesRegex(ValueError, "same endpoint"):
            validate_extended_evidence(soak, listeners, audio, now=NOW)

    def test_missing_or_malformed_endpoint_fingerprint_fails_closed(self):
        for value in (None, "not-a-hash", "A" * 64):
            with self.subTest(value=value):
                soak, listeners, audio = reports()
                listeners["endpoint_fingerprint"] = value
                with self.assertRaisesRegex(ValueError, "valid endpoint fingerprint"):
                    validate_extended_evidence(soak, listeners, audio, now=NOW)

    def test_short_soak_fails(self):
        soak, listeners, audio = reports()
        soak["duration_seconds"] = 3600
        result = validate_extended_evidence(soak, listeners, audio, now=NOW)
        self.assertEqual(result["decision"], "NO_GO")
        self.assertFalse(result["checks"][0]["ok"])

    def test_short_or_partial_audio_decode_fails(self):
        for duration in (3600, 80000, 86399):
            with self.subTest(duration=duration):
                soak, listeners, audio = reports()
                audio["duration_decoded_seconds"] = duration
                result = validate_extended_evidence(soak, listeners, audio, now=NOW)
                self.assertFalse(result["checks"][2]["ok"])

    def test_silence_threshold_is_enforced(self):
        soak, listeners, audio = reports()
        audio["max_silence_seconds"] = 4
        result = validate_extended_evidence(soak, listeners, audio, now=NOW)
        self.assertFalse(result["checks"][2]["ok"])

    def test_every_concurrent_listener_must_succeed(self):
        soak, listeners, audio = reports()
        listeners["successful_listeners"] = 4
        listeners["failed_listeners"] = 1
        listeners["ok"] = False
        result = validate_extended_evidence(soak, listeners, audio, now=NOW)
        self.assertFalse(result["checks"][1]["ok"])

    def test_listener_capacity_is_never_certified(self):
        soak, listeners, audio = reports()
        listeners["capacity_certified"] = True
        result = validate_extended_evidence(soak, listeners, audio, now=NOW)
        self.assertFalse(result["checks"][1]["ok"])

    def test_stale_or_future_dated_evidence_fails_closed(self):
        for stamp in ((NOW - timedelta(hours=3)).isoformat(),
                      (NOW + timedelta(minutes=2)).isoformat()):
            with self.subTest(stamp=stamp):
                soak, listeners, audio = reports()
                soak["generated_at"] = stamp
                with self.assertRaises(ValueError):
                    validate_extended_evidence(soak, listeners, audio, now=NOW)

    def test_timezone_is_required(self):
        soak, listeners, audio = reports()
        soak["generated_at"] = "2026-12-26T17:55:00"
        with self.assertRaisesRegex(ValueError, "timezone"):
            validate_extended_evidence(soak, listeners, audio, now=NOW)

    def test_missing_or_malformed_report_fails_closed(self):
        soak, listeners, audio = reports()
        for value in (None, [], "not-json"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_extended_evidence(value, listeners, audio, now=NOW)

    def test_non_finite_and_boolean_metrics_fail_closed(self):
        for metric, value in (("duration_seconds", float("inf")),
                              ("duration_seconds", True)):
            with self.subTest(metric=metric, value=value):
                soak, listeners, audio = reports()
                soak[metric] = value
                result = validate_extended_evidence(soak, listeners, audio, now=NOW)
                self.assertFalse(result["checks"][0]["ok"])
        soak, listeners, audio = reports()
        audio["max_silence_seconds"] = float("nan")
        result = validate_extended_evidence(soak, listeners, audio, now=NOW)
        self.assertFalse(result["checks"][2]["ok"])

    def test_thresholds_are_bounded(self):
        for kwargs in ({"minimum_duration_seconds": 0},
                       {"minimum_duration_seconds": 86401},
                       {"minimum_listeners": 101}, {"max_age_seconds": 30},
                       {"maximum_silence_seconds": 0.1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                validate_extended_evidence(*reports(), now=NOW, **kwargs)


if __name__ == "__main__":
    unittest.main()
