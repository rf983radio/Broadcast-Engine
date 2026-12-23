import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from news_slot_audit import (
    NewsSlotAuditError, audit_database, audit_news_rows, expected_slots,
)


class NewsSlotAuditTests(unittest.TestCase):
    def setUp(self):
        self.start = datetime.fromisoformat("2026-12-26T00:00:00+05:30")
        self.end = datetime.fromisoformat("2026-12-26T02:00:00+05:30")

    def row(self, identifier, start, duration=300, language="ml", enabled=1):
        return {
            "id": identifier, "title": f"Bulletin {identifier}",
            "language": language, "start_at": start,
            "duration_seconds": duration, "enabled": enabled,
        }

    def complete_rows(self):
        return [
            self.row("n0", "2026-12-26T00:00:00+05:30"),
            self.row("n1", "2026-12-26T00:30:00+05:30"),
            self.row("n2", "2026-12-26T01:00:00+05:30"),
            self.row("n3", "2026-12-26T01:30:00+05:30"),
        ]

    def test_complete_half_hour_schedule_passes(self):
        report = audit_news_rows(self.complete_rows(), self.start, self.end)
        self.assertTrue(report["audit_pass"])
        self.assertEqual(report["expected_slot_count"], 4)
        self.assertEqual(report["missing_slots"], [])

    def test_missing_slot_fails(self):
        report = audit_news_rows(self.complete_rows()[:-1], self.start, self.end)
        self.assertFalse(report["audit_pass"])
        self.assertEqual(len(report["missing_slots"]), 1)
        self.assertIn("01:30:00", report["missing_slots"][0])

    def test_duplicate_slot_fails(self):
        rows = self.complete_rows() + [self.row("duplicate", "2026-12-26T00:30:00+05:30")]
        report = audit_news_rows(rows, self.start, self.end)
        self.assertEqual(len(report["duplicate_slots"]), 1)
        self.assertFalse(report["audit_pass"])

    def test_off_cadence_bulletin_fails(self):
        rows = self.complete_rows() + [self.row("late", "2026-12-26T00:05:00+05:30")]
        report = audit_news_rows(rows, self.start, self.end)
        self.assertEqual([x["id"] for x in report["off_cadence_bulletins"]], ["late"])
        self.assertFalse(report["audit_pass"])

    def test_bulletin_longer_than_slot_fails(self):
        rows = self.complete_rows()
        rows[0] = self.row("long", "2026-12-26T00:00:00+05:30", duration=1900)
        report = audit_news_rows(rows, self.start, self.end)
        self.assertEqual(report["bulletins_overrunning_next_slot"][0]["overlap_seconds"], 100)
        self.assertFalse(report["audit_pass"])

    def test_non_malayalam_record_fails(self):
        rows = self.complete_rows()
        rows[0] = self.row("wrong-language", "2026-12-26T00:00:00+05:30", language="en")
        report = audit_news_rows(rows, self.start, self.end)
        self.assertFalse(report["audit_pass"])
        self.assertTrue(report["invalid_records"])

    def test_disabled_record_does_not_satisfy_slot(self):
        rows = self.complete_rows()
        rows[0]["enabled"] = 0
        report = audit_news_rows(rows, self.start, self.end)
        self.assertIn("2026-12-26T00:00:00+05:30", report["missing_slots"])
        self.assertEqual(len(report["disabled_bulletins"]), 1)

    def test_utc_timestamps_are_converted_to_ist(self):
        utc_start = datetime(2026, 12, 25, 18, 30, tzinfo=timezone.utc)
        utc_end = datetime(2026, 12, 25, 20, 30, tzinfo=timezone.utc)
        slots = expected_slots(utc_start, utc_end)
        self.assertEqual(slots[0].isoformat(), "2026-12-26T00:00:00+05:30")
        report = audit_news_rows(self.complete_rows(), utc_start, utc_end)
        self.assertTrue(report["audit_pass"])

    def test_window_must_align_to_half_hour_boundaries(self):
        with self.assertRaises(NewsSlotAuditError):
            expected_slots(
                datetime.fromisoformat("2026-12-26T00:01:00+05:30"), self.end
            )
        with self.assertRaises(NewsSlotAuditError):
            expected_slots(self.end, self.start)

    def test_naive_timestamps_are_rejected(self):
        with self.assertRaises(NewsSlotAuditError):
            expected_slots(datetime(2026, 12, 26), self.end)

    def test_read_only_database_audit(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "news.sqlite3"
            with sqlite3.connect(db_path) as db:
                db.executescript("""
                    CREATE TABLE news(
                      id TEXT, title TEXT, language TEXT, start_at TEXT,
                      duration_seconds INTEGER, enabled INTEGER
                    );
                    INSERT INTO news VALUES(
                      'n0','Bulletin','ml','2026-12-26T00:00:00+05:30',300,1
                    );
                """)
            before = db_path.read_bytes()
            report = audit_database(db_path, self.start,
                                    datetime.fromisoformat("2026-12-26T00:30:00+05:30"))
            self.assertTrue(report["audit_pass"])
            self.assertEqual(before, db_path.read_bytes())


if __name__ == "__main__":
    unittest.main()
