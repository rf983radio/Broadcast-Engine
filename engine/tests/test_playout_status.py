import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playout_status import RuntimeStatus


class RuntimeStatusTests(unittest.TestCase):
    def test_status_is_atomically_written_and_contains_no_secrets(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "status.json"
            value = RuntimeStatus(path).update(
                "playing", item_id="track-1", title="Test Song",
                kind="music", decision_reason="failover playlist rotation",
                artist="RF983 Artist", language="en",
                programme="Evening Mix", started_at="2026-12-20T18:00:00+05:30",
                restart_count=2, audio_level_dbfs=-18.5,
                silence_seconds=0.0, audio_warning=False,
                peak_dbfs=-1.0, clipped_samples=12, clipping_ratio=0.002,
                clipping_seconds=2.5, clipping_warning=True,
            )
            self.assertEqual(value["state"], "playing")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            raw = path.read_text(encoding="utf-8")
            self.assertNotIn("password", raw.lower())
            self.assertNotIn("icecast://", raw)
            read = RuntimeStatus.read(path)
            self.assertEqual(read["item_id"], "track-1")
            self.assertEqual(read["artist"], "RF983 Artist")
            self.assertEqual(read["programme"], "Evening Mix")
            self.assertEqual(read["decision_reason"], "failover playlist rotation")
            self.assertEqual(read["audio_level_dbfs"], -18.5)
            self.assertEqual(read["peak_dbfs"], -1.0)
            self.assertEqual(read["clipped_samples"], 12)
            self.assertTrue(read["clipping_warning"])
            self.assertFalse(read["audio_warning"])
            self.assertFalse(read["stale"])

    def test_missing_and_corrupt_status_fail_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "missing.json"
            self.assertEqual(RuntimeStatus.read(path)["state"], "offline")
            path.write_text("{broken", encoding="utf-8")
            self.assertEqual(RuntimeStatus.read(path)["state"], "unknown")

    def test_stale_status_is_marked(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "status.json"
            value = {
                "state": "playing", "updated_at":
                (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
            }
            path.write_text(json.dumps(value), encoding="utf-8")
            self.assertTrue(RuntimeStatus.read(path, stale_after_seconds=10)["stale"])

    def test_future_timestamp_and_oversized_status_fail_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "status.json"
            future = datetime.now(timezone.utc) + timedelta(minutes=5)
            path.write_text(json.dumps({
                "state": "playing", "updated_at": future.isoformat()
            }), encoding="utf-8")
            result = RuntimeStatus.read(path)
            self.assertEqual(result["state"], "unknown")
            self.assertTrue(result["stale"])
            path.write_text(" " * 128, encoding="utf-8")
            result = RuntimeStatus.read(path, max_bytes=64)
            self.assertEqual(result["state"], "unknown")
            self.assertTrue(result["stale"])
            path.write_text(json.dumps({"state": "playing", "updated_at": 123}), encoding="utf-8")
            result = RuntimeStatus.read(path)
            self.assertEqual(result["state"], "unknown")
            self.assertTrue(result["stale"])

    def test_invalid_state_and_restart_count_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            status = RuntimeStatus(Path(folder) / "status.json")
            with self.assertRaises(ValueError):
                status.update("broadcasting")
            with self.assertRaises(ValueError):
                status.update("idle", restart_count=-1)
            with self.assertRaises(ValueError):
                status.update("playing", decision_reason="x" * 161)
            with self.assertRaises(ValueError):
                status.update("playing", decision_reason="unsafe\nreason")


if __name__ == "__main__":
    unittest.main()
