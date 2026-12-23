import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from watchdog_status import read_status


class WatchdogStatusTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "watchdog.json"
        self.now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
        self.payload = {
            "service": "rf983-stream-watchdog",
            "state": "healthy",
            "updated_at": self.now.isoformat(),
            "last_checked_at": self.now.isoformat(),
            "checks": 4,
            "last_probe": {
                "ok": True, "audio_decoded": True,
                "silence_checked": True, "decoded_seconds": 8.0,
                "private_url": "https://private.invalid/secret",
            },
        }
        self.write()

    def tearDown(self):
        self.temp.cleanup()

    def write(self, payload=None):
        self.path.write_text(json.dumps(self.payload if payload is None else payload))
        os.chmod(self.path, 0o600)

    def test_reads_fresh_healthy_snapshot_and_allowlists_probe(self):
        result = read_status(self.path, now=self.now, max_age_seconds=120)
        self.assertTrue(result["available"])
        self.assertFalse(result["stale"])
        self.assertEqual(result["state"], "healthy")
        self.assertEqual(result["checks"], 4)
        self.assertTrue(result["last_probe"]["audio_decoded"])
        self.assertNotIn("private_url", result["last_probe"])

    def test_stale_snapshot_is_available_but_not_fresh(self):
        result = read_status(self.path, now=self.now + timedelta(seconds=121), max_age_seconds=120)
        self.assertTrue(result["available"])
        self.assertTrue(result["stale"])

    def test_future_timestamp_fails_closed(self):
        self.payload["updated_at"] = (self.now + timedelta(minutes=2)).isoformat()
        self.write()
        self.assertFalse(read_status(self.path, now=self.now, max_age_seconds=120)["available"])

    def test_future_check_timestamp_fails_closed(self):
        self.payload["last_checked_at"] = (self.now + timedelta(minutes=2)).isoformat()
        self.write()
        self.assertFalse(read_status(self.path, now=self.now, max_age_seconds=120)["available"])

    def test_wrong_service_or_naive_timestamp_fails_closed(self):
        for key, value in (("service", "other"), ("updated_at", "2026-12-22T12:00:00")):
            payload = dict(self.payload)
            payload[key] = value
            self.write(payload)
            self.assertFalse(read_status(self.path, now=self.now, max_age_seconds=120)["available"])

    def test_invalid_counts_states_and_age_bounds_fail_closed(self):
        for key, value in (("checks", True), ("checks", -1), ("state", "unknown")):
            payload = dict(self.payload)
            payload[key] = value
            self.write(payload)
            self.assertFalse(read_status(self.path, now=self.now, max_age_seconds=120)["available"])
        self.assertFalse(read_status(self.path, now=self.now, max_age_seconds=1)["available"])

    def test_symlink_and_hardlink_fail_closed(self):
        link = self.path.with_name("link.json")
        link.symlink_to(self.path)
        self.assertFalse(read_status(link, now=self.now, max_age_seconds=120)["available"])
        hard = self.path.with_name("hard.json")
        os.link(self.path, hard)
        self.assertFalse(read_status(self.path, now=self.now, max_age_seconds=120)["available"])

    def test_fifo_and_parent_traversal_fail_closed_without_blocking(self):
        if not hasattr(os, "mkfifo"):
            self.skipTest("FIFO support is unavailable")
        fifo = self.path.with_name("watchdog.fifo")
        os.mkfifo(fifo)
        self.assertFalse(read_status(fifo, now=self.now, max_age_seconds=120)["available"])
        traversal = self.path.parent / ".." / self.path.parent.name / self.path.name
        self.assertFalse(read_status(traversal, now=self.now, max_age_seconds=120)["available"])

    def test_final_component_symlink_swap_is_rejected_at_open(self):
        if os.name != "posix":
            self.skipTest("descriptor-relative no-follow open requires POSIX")
        target = self.path.with_name("trusted.json")
        target.write_text(json.dumps(self.payload), encoding="utf-8")
        os.chmod(target, 0o600)
        original_open = os.open
        swapped = False

        def swap_before_open(path, flags, *args, **kwargs):
            nonlocal swapped
            if path == self.path.name and kwargs.get("dir_fd") is not None and not swapped:
                self.path.unlink()
                self.path.symlink_to(target)
                swapped = True
            return original_open(path, flags, *args, **kwargs)

        with patch("watchdog_status.os.open", side_effect=swap_before_open):
            result = read_status(self.path, now=self.now, max_age_seconds=120)
        self.assertTrue(swapped)
        self.assertFalse(result["available"])

    def test_insecure_mode_fails_closed(self):
        if os.name != "posix":
            self.skipTest("POSIX permission bits are unavailable")
        os.chmod(self.path, 0o644)
        self.assertFalse(read_status(self.path, now=self.now, max_age_seconds=120)["available"])

    def test_oversized_and_malformed_files_fail_closed(self):
        self.path.write_text("{" * 70000)
        os.chmod(self.path, 0o600)
        self.assertFalse(read_status(self.path, now=self.now, max_age_seconds=120)["available"])


if __name__ == "__main__":
    unittest.main()
