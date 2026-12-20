import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from watchdog_status import read_monitor_events, read_monitor_status


class MonitorReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "monitor.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_or_invalid_report_is_not_healthy(self):
        self.assertFalse(read_monitor_status(self.path)["available"])
        self.path.write_text('{"status":"healthy-ish"}', encoding="utf-8")
        result = read_monitor_status(self.path)
        self.assertFalse(result["available"])
        self.assertEqual(result["status"], "unknown")

    def test_status_allowlists_checks_and_redacts_endpoint_details(self):
        self.path.write_text(json.dumps({
            "status": "degraded", "ok": False, "checked_at": "2026-12-20T10:00:00Z",
            "stream_url": "https://secret.example/live",
            "checks": [
                {"name": "public_stream", "ok": False, "detail": "failed https://secret.example/live"},
                {"name": "unexpected", "ok": True, "detail": "should not appear"}
            ],
            "configuration": {"public_stream_configured": True, "token": "secret"}
        }), encoding="utf-8")
        result = read_monitor_status(self.path)
        self.assertTrue(result["available"])
        self.assertEqual(len(result["checks"]), 1)
        self.assertNotIn("secret.example", result["checks"][0]["detail"])
        self.assertNotIn("stream_url", result)
        self.assertNotIn("token", result["configuration"])

    def test_history_is_bounded_allowlisted_and_tolerates_bad_rows(self):
        self.path.write_text(json.dumps({
            "status": "healthy", "ok": True, "checked_at": "now", "checks": [],
            "history": [
                {"event": "incident_opened", "status": "degraded", "at": "one", "occurrences": 3, "url": "secret"},
                {"event": "untrusted", "status": "healthy", "at": "two"}
            ]
        }), encoding="utf-8")
        result = read_monitor_events(self.path, 500)
        self.assertTrue(result["available"])
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["occurrences"], 3)
        self.assertNotIn("url", result["items"][0])


if __name__ == "__main__":
    unittest.main()
