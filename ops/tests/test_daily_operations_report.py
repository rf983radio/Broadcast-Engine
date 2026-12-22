import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from daily_operations_report import audit_schedule, build_daily_report, write_private_report


class DailyOperationsReportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = self.root / "automation.sqlite3"
        self.media = self.root / "media"
        self.media.mkdir()
        (self.media / "news.mp3").write_bytes(b"audio")
        with sqlite3.connect(self.db) as db:
            db.executescript("""
                CREATE TABLE programmes(id TEXT,title TEXT,start_at TEXT,end_at TEXT,timezone TEXT,enabled INTEGER);
                CREATE TABLE news(id TEXT,title TEXT,media_path TEXT,language TEXT,start_at TEXT,duration_seconds INTEGER,enabled INTEGER);
            """)
    def tearDown(self):
        self.temp.cleanup()
    def add_programme(self, row):
        with sqlite3.connect(self.db) as db:
            db.execute("INSERT INTO programmes VALUES(?,?,?,?,?,1)", row)
    def add_news(self, row):
        with sqlite3.connect(self.db) as db:
            db.execute("INSERT INTO news VALUES(?,?,?,?,?,?,1)", row)

    def test_clean_schedule_passes(self):
        self.add_programme(("p1", "Morning", "2026-12-23T08:00:00+05:30",
                            "2026-12-23T09:00:00+05:30", "Asia/Kolkata"))
        self.add_news(("n1", "വാർത്ത", "news.mp3", "ml",
                       "2026-12-23T08:30:00+05:30", 300))
        report = audit_schedule(self.db, self.media, "2026-12-22T12:00:00+00:00")
        self.assertTrue(report["ok"])
        self.assertEqual(report["enabled_news_items"], 1)

    def test_overlaps_are_release_blockers_not_warnings(self):
        self.add_programme(("p1", "A", "2026-12-23T08:00:00+00:00",
                            "2026-12-23T10:00:00+00:00", "UTC"))
        self.add_programme(("p2", "B", "2026-12-23T09:00:00+00:00",
                            "2026-12-23T11:00:00+00:00", "UTC"))
        report = audit_schedule(self.db, self.media)
        self.assertFalse(report["ok"])
        self.assertEqual(len(report["overlaps"]), 1)
        self.assertEqual(report["overlaps"][0]["severity"], "blocker")
        self.assertIn("programme_overlap_requires_operator_resolution",
                      [item["reason"] for item in report["failures"]])

    def test_adjacent_programmes_do_not_overlap(self):
        self.add_programme(("p1", "A", "2026-12-23T08:00:00+00:00",
                            "2026-12-23T09:00:00+00:00", "UTC"))
        self.add_programme(("p2", "B", "2026-12-23T09:00:00+00:00",
                            "2026-12-23T10:00:00+00:00", "UTC"))
        report = audit_schedule(self.db, self.media)
        self.assertTrue(report["ok"])
        self.assertEqual(report["overlaps"], [])

    def test_nested_programme_windows_are_blocked(self):
        self.add_programme(("outer", "A", "2026-12-23T08:00:00+00:00",
                            "2026-12-23T12:00:00+00:00", "UTC"))
        self.add_programme(("inner", "B", "2026-12-23T09:00:00+00:00",
                            "2026-12-23T10:00:00+00:00", "UTC"))
        report = audit_schedule(self.db, self.media)
        self.assertFalse(report["ok"])
        self.assertEqual(len(report["overlaps"]), 1)
        self.assertEqual(set(report["overlaps"][0]["programme_ids"]),
                         {"outer", "inner"})

    def test_overlap_blocks_combined_daily_operations_readiness(self):
        self.add_programme(("p1", "A", "2026-12-23T08:00:00+00:00",
                            "2026-12-23T10:00:00+00:00", "UTC"))
        self.add_programme(("p2", "B", "2026-12-23T09:00:00+00:00",
                            "2026-12-23T11:00:00+00:00", "UTC"))
        with patch("daily_operations_report.run_readiness",
                   return_value={"part5_ready": True,
                                 "checked_at": "2026-12-22T12:00:00+00:00"}):
            report = build_daily_report(
                self.db, self.media, self.root / "rights.json",
                at="2026-12-22T12:00:00+00:00", environ={})
        self.assertFalse(report["daily_operations_ready"])
        self.assertFalse(report["checks"]["schedule_integrity"]["ok"])
        self.assertFalse(report["broadcast_authorized"])

    def test_naive_timestamps_fail_closed(self):
        self.add_programme(("p1", "A", "2026-12-23T08:00:00",
                            "2026-12-23T09:00:00", "UTC"))
        self.assertFalse(audit_schedule(self.db, self.media)["ok"])

    def test_invalid_timezone_fails_closed(self):
        self.add_programme(("p1", "A", "2026-12-23T08:00:00+00:00",
                            "2026-12-23T09:00:00+00:00", "Not/AZone"))
        self.assertFalse(audit_schedule(self.db, self.media)["ok"])

    def test_non_malayalam_news_is_blocked(self):
        self.add_news(("n1", "News", "news.mp3", "en",
                       "2026-12-23T08:30:00+05:30", 300))
        self.assertFalse(audit_schedule(self.db, self.media)["ok"])

    def test_news_path_traversal_is_blocked(self):
        self.add_news(("n1", "News", "../secret.mp3", "ml",
                       "2026-12-23T08:30:00+05:30", 300))
        self.assertFalse(audit_schedule(self.db, self.media)["ok"])

    def test_missing_news_media_is_blocked(self):
        self.add_news(("n1", "News", "missing.mp3", "ml",
                       "2026-12-23T08:30:00+05:30", 300))
        self.assertFalse(audit_schedule(self.db, self.media)["ok"])

    def test_missing_schema_blocks(self):
        with sqlite3.connect(self.db) as db:
            db.execute("DROP TABLE news")
        self.assertFalse(audit_schedule(self.db, self.media)["ok"])

    def test_read_only_audit_does_not_change_database(self):
        before = self.db.stat().st_mtime_ns
        audit_schedule(self.db, self.media)
        self.assertEqual(before, self.db.stat().st_mtime_ns)

    def test_private_report_is_owner_only(self):
        target = self.root / "reports" / "daily.json"
        write_private_report(target, {"ok": True})
        self.assertEqual(json.loads(target.read_text()), {"ok": True})
        if os.name == "posix":
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            self.assertEqual(target.parent.stat().st_mode & 0o777, 0o700)

    def test_symlinked_report_path_is_rejected(self):
        real = self.root / "real"
        real.mkdir()
        link = self.root / "linked"
        link.symlink_to(real, target_is_directory=True)
        with self.assertRaises(ValueError):
            write_private_report(link / "daily.json", {"ok": True})


if __name__ == "__main__":
    unittest.main()
