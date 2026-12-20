import sys
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "engine"))
from runtime_status_check import evaluate


class RuntimeStatusCheckTests(unittest.TestCase):
    def test_fresh_playing_heartbeat_is_healthy(self):
        now = datetime.now(timezone.utc)
        snapshot = {"state": "playing", "updated_at": now.isoformat()}
        self.assertTrue(evaluate(snapshot, 20, now)[0])

    def test_stale_or_offline_heartbeat_fails(self):
        now = datetime.now(timezone.utc)
        old = {"state": "playing", "updated_at": (now - timedelta(seconds=60)).isoformat()}
        self.assertFalse(evaluate(old, 20, now)[0])
        self.assertFalse(evaluate({"state": "offline"}, 20, now)[0])

    def test_future_heartbeat_fails(self):
        now = datetime.now(timezone.utc)
        future = {"state": "idle", "updated_at": (now + timedelta(minutes=2)).isoformat()}
        self.assertFalse(evaluate(future, 20, now)[0])


if __name__ == "__main__":
    unittest.main()
