import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from continuous_monitor import evaluate_snapshot, run_once, update_history, write_report
from playout_status import RuntimeStatus


class ContinuousMonitorTests(unittest.TestCase):
    def test_healthy_requires_all_three_independent_checks(self):
        runtime = {"state": "playing", "stale": False}
        control = {"ok": True, "detail": "confirmed"}
        stream = {"ok": True}
        result = evaluate_snapshot(runtime, control, stream)
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "healthy")
        self.assertEqual(len(result["checks"]), 3)

    def test_stale_heartbeat_or_failed_public_stream_degrades(self):
        result = evaluate_snapshot(
            {"state": "playing", "stale": True},
            {"ok": True, "detail": "confirmed"},
            {"ok": False},
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "degraded")

    def test_run_once_uses_private_status_and_injected_probes(self):
        with tempfile.TemporaryDirectory() as folder:
            status_path = Path(folder) / "status.json"
            RuntimeStatus(status_path).update("playing", title="Fixture")
            calls = []
            def control(url, timeout):
                calls.append(("control", url, timeout))
                return {"ok": True, "detail": "confirmed"}
            def stream(url, timeout, max_bytes):
                calls.append(("stream", url, timeout, max_bytes))
                return {"ok": True}
            result = run_once({
                "RF983_PLAYOUT_STATUS_FILE": str(status_path),
                "RF983_MONITOR_CONTROL_URL": "http://127.0.0.1:8783/health",
                "RF983_PUBLIC_STREAM_URL": "https://radio.example/stream",
            }, control_probe_fn=control, stream_probe_fn=stream)
            self.assertTrue(result["ok"])
            self.assertEqual(calls[0][0], "control")
            self.assertEqual(calls[1][0], "stream")
            self.assertNotIn("https://radio.example/stream", json.dumps(result))

    def test_missing_stream_configuration_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            status_path = Path(folder) / "status.json"
            RuntimeStatus(status_path).update("playing")
            result = run_once({
                "RF983_PLAYOUT_STATUS_FILE": str(status_path),
                "RF983_MONITOR_CONTROL_URL": "http://127.0.0.1:8783/health",
            }, control_probe_fn=lambda *_a, **_k: {"ok": True, "detail": "ok"})
            self.assertFalse(result["ok"])
            self.assertFalse(result["configuration"]["public_stream_configured"])

    def test_incident_history_deduplicates_and_records_recovery(self):
        now = "2026-12-20T12:00:00+00:00"
        first = update_history({"ok": False, "status": "degraded", "checked_at": now}, None)
        second = update_history({"ok": False, "status": "degraded", "checked_at": now}, first)
        self.assertEqual(len(second["history"]), 1)
        self.assertEqual(second["history"][0]["occurrences"], 2)
        healthy = update_history({"ok": True, "status": "healthy", "checked_at": now}, second)
        self.assertEqual(healthy["history"][-1]["event"], "recovered")

    def test_report_is_atomic_and_private(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "monitor.json"
            write_report(path, {"ok": True})
            self.assertEqual(json.loads(path.read_text()), {"ok": True})
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
