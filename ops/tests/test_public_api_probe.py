import io
import json
from datetime import datetime, timezone, timedelta
import sys
import unittest
from pathlib import Path
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from public_api_probe import probe_public_api, _validate_payload


class FakeResponse:
    def __init__(self, payload, status=200, content_type="application/json"):
        self.status = status
        self.headers = {"Content-Type": content_type}
        self.body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def getcode(self):
        return self.status

    def read(self, size=-1):
        return self.body[:size]


class FakeOpener:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.request = None
        self.timeout = None

    def open(self, request, timeout):
        self.request = request
        self.timeout = timeout
        if self.error:
            raise self.error
        return self.response


def good_payload():
    return {
        "status": "playing",
        "title": "Test track",
        "kind": "music",
        "item_id": "track-1",
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "stale": False,
        "listener_status": "healthy",
        "listener_verified": True,
        "listener_checked_at": datetime.now(timezone.utc).isoformat(),
    }


class PublicApiProbeTests(unittest.TestCase):
    def test_valid_public_contract_passes(self):
        opener = FakeOpener(FakeResponse(good_payload()))
        report = probe_public_api("https://radio.rf983.in", opener_factory=lambda: opener)
        self.assertTrue(report["ok"])
        self.assertEqual(report["decision"], "GO")
        self.assertEqual(opener.request.full_url, "https://radio.rf983.in/api/live")
        self.assertEqual(opener.request.get_method(), "GET")
        self.assertEqual(opener.timeout, 10.0)

    def test_offline_listener_is_valid_contract_state(self):
        payload = good_payload()
        payload["listener_status"] = "offline"
        payload["listener_verified"] = False
        self.assertTrue(_validate_payload(payload)[0])

    def test_launch_probe_rejects_old_heartbeats_even_when_stale_flag_is_false(self):
        now = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
        for field in ("updated_at", "listener_checked_at"):
            with self.subTest(field=field):
                payload = good_payload()
                payload[field] = (now - timedelta(seconds=121)).isoformat()
                opener = FakeOpener(FakeResponse(payload))
                report = probe_public_api(
                    "https://radio.rf983.in",
                    opener_factory=lambda: opener,
                    clock=lambda: now,
                )
                self.assertFalse(report["ok"])
                self.assertIn(
                    "public_api_heartbeat_freshness",
                    {item["name"] for item in report["checks"]},
                )

    def test_launch_probe_rejects_heartbeat_far_in_future(self):
        now = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
        payload = good_payload()
        payload["updated_at"] = (now + timedelta(seconds=31)).isoformat()
        opener = FakeOpener(FakeResponse(payload))
        report = probe_public_api(
            "https://radio.rf983.in",
            opener_factory=lambda: opener,
            clock=lambda: now,
        )
        self.assertFalse(report["ok"])

    def test_launch_probe_accepts_heartbeat_within_clock_skew_window(self):
        now = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
        payload = good_payload()
        payload["updated_at"] = (now + timedelta(seconds=30)).isoformat()
        payload["listener_checked_at"] = (now - timedelta(seconds=120)).isoformat()
        opener = FakeOpener(FakeResponse(payload))
        report = probe_public_api(
            "https://radio.rf983.in",
            opener_factory=lambda: opener,
            clock=lambda: now,
        )
        self.assertTrue(report["ok"])

    def test_launch_probe_rejects_stale_playout_even_when_listener_reports_healthy(self):
        payload = good_payload()
        payload["stale"] = True
        opener = FakeOpener(FakeResponse(payload))
        report = probe_public_api("https://radio.rf983.in", opener_factory=lambda: opener)
        self.assertFalse(report["ok"])
        self.assertIn("public_api_on_air_state", {item["name"] for item in report["checks"]})

    def test_launch_probe_rejects_non_playing_status(self):
        payload = good_payload()
        payload["status"] = "offline"
        opener = FakeOpener(FakeResponse(payload))
        report = probe_public_api("https://radio.rf983.in", opener_factory=lambda: opener)
        self.assertFalse(report["ok"])

    def test_launch_probe_rejects_unverified_listener(self):
        payload = good_payload()
        payload["listener_status"] = "offline"
        payload["listener_verified"] = False
        opener = FakeOpener(FakeResponse(payload))
        report = probe_public_api("https://radio.rf983.in", opener_factory=lambda: opener)
        self.assertFalse(report["ok"])

    def test_launch_probe_requires_both_live_heartbeat_timestamps(self):
        for field in ("updated_at", "listener_checked_at"):
            with self.subTest(field=field):
                payload = good_payload()
                payload[field] = None
                opener = FakeOpener(FakeResponse(payload))
                report = probe_public_api("https://radio.rf983.in", opener_factory=lambda: opener)
                self.assertFalse(report["ok"])

    def test_unknown_fields_fail_closed(self):
        payload = good_payload()
        payload["operator_token"] = "do-not-leak"
        valid, detail = _validate_payload(payload)
        self.assertFalse(valid)
        self.assertIn("allowlist", detail)

    def test_required_listener_verification_fields_are_required(self):
        payload = good_payload()
        del payload["listener_verified"]
        self.assertFalse(_validate_payload(payload)[0])

    def test_non_string_update_timestamp_is_rejected(self):
        payload = good_payload()
        payload["updated_at"] = True
        self.assertFalse(_validate_payload(payload)[0])

    def test_naive_or_malformed_update_timestamp_is_rejected(self):
        for value in ("2026-12-22T10:00:00", "not-a-date"):
            with self.subTest(value=value):
                payload = good_payload()
                payload["updated_at"] = value
                self.assertFalse(_validate_payload(payload)[0])

    def test_null_update_timestamp_is_valid_when_engine_has_no_heartbeat(self):
        payload = good_payload()
        payload["updated_at"] = None
        self.assertTrue(_validate_payload(payload)[0])

    def test_non_boolean_stale_flag_is_rejected(self):
        payload = good_payload()
        payload["stale"] = "false"
        self.assertFalse(_validate_payload(payload)[0])

    def test_unrecognised_listener_state_is_rejected(self):
        payload = good_payload()
        payload["listener_status"] = "connected-ish"
        self.assertFalse(_validate_payload(payload)[0])

    def test_listener_timestamp_must_be_timezone_aware_or_null(self):
        for value in ("2026-12-22T10:00:00", "not-a-date", True):
            with self.subTest(value=value):
                payload = good_payload()
                payload["listener_checked_at"] = value
                self.assertFalse(_validate_payload(payload)[0])
        payload = good_payload()
        payload["listener_checked_at"] = None
        self.assertTrue(_validate_payload(payload)[0])

    def test_listener_verified_must_match_healthy_status(self):
        payload = good_payload()
        payload["listener_status"] = "offline"
        payload["listener_verified"] = True
        self.assertFalse(_validate_payload(payload)[0])
        payload["listener_status"] = "healthy"
        payload["listener_verified"] = False
        self.assertFalse(_validate_payload(payload)[0])

    def test_invalid_json_fails(self):
        opener = FakeOpener(FakeResponse(b"{not-json"))
        report = probe_public_api("https://radio.rf983.in", opener_factory=lambda: opener)
        self.assertFalse(report["ok"])
        self.assertIn("public_api_json", {item["name"] for item in report["checks"]})

    def test_wrong_content_type_fails(self):
        opener = FakeOpener(FakeResponse(good_payload(), content_type="text/html"))
        report = probe_public_api("https://radio.rf983.in", opener_factory=lambda: opener)
        self.assertFalse(report["ok"])
        self.assertIn("public_api_content_type", {item["name"] for item in report["checks"]})

    def test_non_200_fails(self):
        opener = FakeOpener(FakeResponse(good_payload(), status=503))
        report = probe_public_api("https://radio.rf983.in", opener_factory=lambda: opener)
        self.assertFalse(report["ok"])

    def test_oversized_response_fails(self):
        opener = FakeOpener(FakeResponse(b"x" * (64 * 1024 + 1)))
        report = probe_public_api("https://radio.rf983.in", opener_factory=lambda: opener)
        self.assertFalse(report["ok"])
        self.assertIn("public_api_response_size", {item["name"] for item in report["checks"]})

    def test_redirect_or_transport_http_error_fails(self):
        error = HTTPError("https://radio.rf983.in/api/live", 302, "redirect", {}, io.BytesIO())
        opener = FakeOpener(error=error)
        report = probe_public_api("https://radio.rf983.in", opener_factory=lambda: opener)
        self.assertFalse(report["ok"])

    def test_credentials_and_non_origin_urls_are_rejected(self):
        for value in (
            "https://user:secret@radio.rf983.in",
            "https://radio.rf983.in/api",
            "https://radio.rf983.in:8443",
            "http://radio.rf983.in",
            "https://radio.rf983.in?token=secret",
        ):
            with self.subTest(value=value):
                report = probe_public_api(value)
                self.assertFalse(report["ok"])

    def test_report_does_not_echo_urls_or_response_secrets(self):
        secret = "top-secret-token"
        payload = good_payload()
        payload["operator_token"] = secret
        opener = FakeOpener(FakeResponse(payload))
        report = probe_public_api("https://radio.rf983.in", opener_factory=lambda: opener)
        rendered = json.dumps(report)
        self.assertNotIn(secret, rendered)
        self.assertNotIn("radio.rf983.in", rendered)


if __name__ == "__main__":
    unittest.main()
