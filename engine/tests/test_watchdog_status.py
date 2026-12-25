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
                           "silence_checked": True, "max_silence_seconds": 0.4,
                           "silence_seconds": 0.8, "silence_intervals": 2,
                           "stream_url": "https://secret.example/live"},
            "private_url": "https://secret.example/private"
        }), encoding="utf-8")

    def test_fresh_status_is_available_and_allowlisted(self):
        self.write(self.now.isoformat())
        result = read_status(self.path, now=self.now, max_age=60)
        self.assertTrue(result["available"])
        self.assertFalse(result["stale"])
        self.assertTrue(result["last_probe"]["audio_decoded"])
        self.assertEqual(result["last_probe"]["max_silence_seconds"], 0.4)
        self.assertTrue(result["last_probe"]["silence_checked"])
        self.assertNotIn("private_url", result)
        self.assertNotIn("stream_url", str(result))


    def test_invalid_metric_types_and_out_of_range_values_are_not_exposed(self):
        self.write(self.now.isoformat())
        value = json.loads(self.path.read_text(encoding="utf-8"))
        value["last_probe"].update({
            "max_silence_seconds": "https://secret.example/metric",
            "silence_seconds": float("inf"),
            "silence_intervals": True,
            "silence_checked": "yes",
        })
        self.path.write_text(json.dumps(value), encoding="utf-8")
        result = read_status(self.path, now=self.now, max_age=60)
        self.assertNotIn("max_silence_seconds", result["last_probe"])
        self.assertNotIn("silence_seconds", result["last_probe"])
        self.assertNotIn("silence_intervals", result["last_probe"])
        self.assertNotIn("silence_checked", result["last_probe"])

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