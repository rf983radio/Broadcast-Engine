import json
import sys
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone, timedelta

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runtime_status import RuntimeStatus, read_status, STATES


class RuntimeStatusTests(unittest.TestCase):
    def test_atomic_snapshot_contains_only_safe_runtime_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "runtime.json"
            status = RuntimeStatus(path)
            item = {"id": "track-1", "kind": "music", "title": "Sample"}
            result = status.update("playing", publisher_pid=123, current_item=item)
            self.assertEqual(read_status(path), result)
            self.assertEqual(result["state"], "playing")
            self.assertNotIn("source_url", result)
            self.assertEqual(result["sequence"], 1)

    def test_rejects_invalid_state_and_unsafe_item_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            status = RuntimeStatus(Path(directory) / "runtime.json")
            with self.assertRaises(ValueError):
                status.update("broadcasting")
            with self.assertRaises(ValueError):
                status.update("playing", current_item={"title": "x", "secret": "y"})

    def test_missing_or_corrupt_status_is_nonfatal_and_offline(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.json"
            self.assertEqual(read_status(path)["state"], "offline")
            path.write_text("{broken", encoding="utf-8")
            self.assertEqual(read_status(path)["state"], "unknown")

    def test_states_are_bounded(self):
        self.assertEqual(len(STATES), 7)


if __name__ == "__main__":
    unittest.main()
