import tempfile
import unittest
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from health import IncidentLedger, evaluate

class HealthTests(unittest.TestCase):
    def test_playing_fresh_is_healthy(self):
        result = evaluate({"state": "playing", "stale": False, "restart_count": 2})
        self.assertEqual(result["status"], "healthy")
        self.assertEqual(result["restart_count"], 2)

    def test_stale_playing_is_critical(self):
        result = evaluate({"state": "playing", "stale": True})
        self.assertEqual(result["code"], "playout_unavailable")
        self.assertEqual(result["status"], "critical")

    def test_idle_is_warning_not_live(self):
        result = evaluate({"state": "idle", "stale": False})
        self.assertEqual(result["status"], "degraded")

    def test_incident_deduplication_and_resolution(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = IncidentLedger(Path(folder) / "health.sqlite3")
            issue = evaluate({"state": "recovering", "stale": False, "error": "publisher_runtime_brokenpipeerror"}, checked_at="2026-12-20T10:00:00+00:00")
            first = ledger.observe(issue)
            second = ledger.observe({**issue, "checked_at": "2026-12-20T10:01:00+00:00"})
            self.assertEqual(first["id"], second["id"])
            self.assertEqual(second["occurrences"], 2)
            ledger.observe(evaluate({"state": "playing", "stale": False}, checked_at="2026-12-20T10:02:00+00:00"))
            history = ledger.list()
            self.assertEqual(history[0]["status"], "resolved")
            self.assertEqual(history[0]["resolved_at"], "2026-12-20T10:02:00+00:00")

    def test_changed_failure_resolves_old_incident(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = IncidentLedger(Path(folder) / "health.sqlite3")
            ledger.observe(evaluate({"state": "recovering", "stale": False, "error": "publisher_start_oserror"}))
            current = ledger.observe(evaluate({"state": "offline", "stale": True}))
            self.assertEqual(current["code"], "playout_unavailable")
            rows = ledger.list()
            self.assertEqual(sum(row["status"] == "active" for row in rows), 1)
            self.assertEqual(sum(row["status"] == "resolved" for row in rows), 1)

    def test_sustained_silence_is_degraded(self):
        result = evaluate({"state": "playing", "stale": False, "audio_warning": True, "silence_seconds": 18.0})
        self.assertEqual(result["status"], "degraded")
        self.assertEqual(result["code"], "sustained_audio_silence")
        self.assertTrue(result["audio_warning"])
        self.assertEqual(result["silence_seconds"], 18.0)

    def test_sustained_clipping_is_degraded(self):
        result = evaluate({"state": "playing", "stale": False,
                          "clipping_warning": True, "clipping_seconds": 3.0,
                          "peak_dbfs": -0.1, "clipped_samples": 250})
        self.assertEqual(result["status"], "degraded")
        self.assertEqual(result["code"], "sustained_audio_clipping")
        self.assertTrue(result["clipping_warning"])
        self.assertEqual(result["clipped_samples"], 250)

    def test_incident_limit_validation(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = IncidentLedger(Path(folder) / "health.sqlite3")
            with self.assertRaises(ValueError):
                ledger.list(0)

if __name__ == "__main__":
    unittest.main()