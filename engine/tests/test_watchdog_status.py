import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from watchdog_status import read_status


class WatchdogStatusTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "watchdog.json"
        self.now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, stamp):
        self.path.write_text(json.dumps({
            "state": "healthy", "updated_at": stamp,
            "last_probe": {"ok": True, "audio_decoded": True,
                           "stream_url": "https://secret.example/live"},
            "private_url": "https://secret.example/private"
        }), encoding="utf-8")

    def test_fresh_status_is_available_and_allowlisted(self):
        self.write(self.now.isoformat())
        result = read_status(self.path, now=self.now, max_age=60)
        self.assertTrue(result["available"])
        self.assertFalse(result["stale"])
        self.assertTrue(result["last_probe"]["audio_decoded"])
        self.assertNotIn("private_url", result)
        self.assertNotIn("stream_url", str(result))

    def test_stale_status_is_marked(self):
        self.write((self.now - timedelta(minutes=5)).isoformat())
        result = read_status(self.path, now=self.now, max_age=60)
        self.assertTrue(result["available"])
        self.assertTrue(result["stale"])

    def test_future_and_timezone_naive_status_fail_closed(self):
        self.write((self.now + timedelta(minutes=5)).isoformat())
        self.assertFalse(read_status(self.path, now=self.now)["available"])
        self.write("2026-12-20T12:00:00")
        self.assertFalse(read_status(self.path, now=self.now)["available"])

    def test_missing_timestamp_fails_closed(self):
        self.path.write_text(json.dumps({"state": "healthy"}), encoding="utf-8")
        self.assertFalse(read_status(self.path, now=self.now)["available"])

    def test_invalid_age_limit_fails_closed(self):
        self.write(self.now.isoformat())
        self.assertFalse(read_status(self.path, now=self.now, max_age=0)["available"])


if __name__ == "__main__":
    unittest.main()