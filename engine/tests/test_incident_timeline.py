import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from incident_timeline import build_timeline


class IncidentTimelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.monitor = self.root / "monitor.json"
        self.watchdog = self.root / "watchdog.jsonl"
        stamp = datetime.now(timezone.utc).isoformat()
        self.monitor.write_text(json.dumps({
            "ok": False, "status": "degraded", "checked_at": stamp,
            "checks": [
                {"name": "runtime_heartbeat", "ok": True},
                {"name": "control_api", "ok": True},
                {"name": "public_stream", "ok": False},
            ],
            "history": [
                {"event": "incident_opened", "status": "degraded",
                 "at": stamp, "occurrences": 3},
                {"event": "recovered", "status": "healthy",
                 "at": stamp, "occurrences": 1},
                {"event": "ignored", "status": "degraded", "at": stamp},
            ],
        }), encoding="utf-8")
        self.watchdog.write_text(json.dumps({
            "event": "state_changed", "from": "healthy", "to": "degraded",
            "at": stamp, "reason": "listener timeout at https://private.example/live",
        }) + "\\n", encoding="utf-8")
        self.stamp = stamp

    def tearDown(self):
        self.tmp.cleanup()

    def test_merges_sources_and_sorts_newest_first(self):
        health = [{
            "code": "playout_unavailable", "severity": "critical",
            "status": "active", "last_seen": self.stamp, "occurrences": 4,
            "first_seen": self.stamp,
        }]
        report = build_timeline(health, monitor_path=self.monitor,
                                watchdog_path=self.watchdog)
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(report["summary"]["sources"], {
            "engine_health": True, "independent_monitor": True,
            "public_audio_watchdog": True,
        })
        self.assertEqual(report["summary"]["total_available"], 4)
        self.assertEqual(report["items"][0]["source"], "public_audio_watchdog")
        self.assertIn("[endpoint redacted]", report["items"][0]["detail"])
        self.assertNotIn("private.example", str(report))
        self.assertIn("engine_health", {x["source"] for x in report["items"]})
        self.assertIn("independent_monitor", {x["source"] for x in report["items"]})

    def test_resolved_health_incident_adds_recovery_marker(self):
        row = {
            "code": "sustained_audio_silence", "severity": "warning",
            "status": "resolved", "last_seen": self.stamp,
            "resolved_at": self.stamp, "occurrences": 2,
        }
        report = build_timeline([row], monitor_path=self.root / "missing.json",
                                watchdog_path=self.root / "missing.jsonl")
        self.assertTrue(any(x["state"] == "recovered" for x in report["items"]))
        self.assertFalse(report["summary"]["sources"]["independent_monitor"])
        self.assertFalse(report["summary"]["sources"]["public_audio_watchdog"])

    def test_invalid_and_timezone_naive_timestamps_are_excluded(self):
        rows = [
            {"code": "bad", "status": "active", "last_seen": "not-a-time"},
            {"code": "naive", "status": "active", "last_seen": "2026-12-20T12:00:00"},
        ]
        report = build_timeline(rows, monitor_path=self.root / "missing.json",
                                watchdog_path=self.root / "missing.jsonl")
        self.assertEqual(report["items"], [])

    def test_limit_is_validated_and_applied(self):
        rows = [{
            "code": "issue-" + str(i), "severity": "warning",
            "status": "active", "last_seen": self.stamp, "occurrences": 1,
        } for i in range(5)]
        report = build_timeline(rows, monitor_path=self.root / "missing.json",
                                watchdog_path=self.root / "missing.jsonl", limit=2)
        self.assertEqual(len(report["items"]), 2)
        self.assertEqual(report["summary"]["total_available"], 5)
        with self.assertRaises(ValueError):
            build_timeline([], limit=0)
        with self.assertRaises(ValueError):
            build_timeline([], limit=101)

    def test_sensitive_strings_are_redacted(self):
        rows = [{
            "code": "token=super-secret", "severity": "critical",
            "status": "active", "last_seen": self.stamp, "occurrences": 1,
        }]
        report = build_timeline(rows, monitor_path=self.root / "missing.json",
                                watchdog_path=self.root / "missing.jsonl")
        self.assertNotIn("super-secret", str(report))
        self.assertIn("[redacted]", str(report))


if __name__ == "__main__":
    unittest.main()
