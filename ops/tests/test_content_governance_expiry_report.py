import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from content_governance_expiry_report import build_report


class ContentGovernanceExpiryReportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "governance.sqlite3"
        with sqlite3.connect(self.database) as db:
            db.executescript("""
                CREATE TABLE content_rights(
                    rights_id TEXT, asset_id TEXT, valid_until TEXT, status TEXT
                );
                CREATE TABLE news_sources(
                    source_id TEXT, publisher TEXT, canonical_domain TEXT,
                    review_expires_at TEXT, enabled INTEGER
                );
                CREATE TABLE news_items(
                    news_id TEXT, headline_ml TEXT, expires_at TEXT
                );
                CREATE TABLE news(id TEXT, enabled INTEGER);
            """)
        self.now = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)

    def tearDown(self):
        self.temp.cleanup()

    def add(self, sql, values):
        with sqlite3.connect(self.database) as db:
            db.execute(sql, values)

    def test_future_expiries_are_reported_as_warnings(self):
        future = (self.now + timedelta(days=5)).isoformat()
        self.add("INSERT INTO content_rights VALUES(?,?,?,?)",
                 ("r1", "a1", future, "approved"))
        self.add("INSERT INTO news_sources VALUES(?,?,?,?,?)",
                 ("s1", "Publisher", "example.org", future, 1))
        self.add("INSERT INTO news VALUES(?,?)", ("n1", 1))
        self.add("INSERT INTO news_items VALUES(?,?,?)", ("n1", "വാർത്ത", future))
        report = build_report(self.database, 14, self.now.isoformat())
        self.assertTrue(report["ok"])
        self.assertEqual(report["counts"]["expiring_rights"], 1)
        self.assertEqual(report["counts"]["expiring_source_reviews"], 1)
        self.assertEqual(report["counts"]["expiring_news"], 1)

    def test_expired_approvals_block_report(self):
        past = (self.now - timedelta(days=1)).isoformat()
        self.add("INSERT INTO content_rights VALUES(?,?,?,?)",
                 ("r1", "a1", past, "approved"))
        report = build_report(self.database, 14, self.now.isoformat())
        self.assertFalse(report["ok"])
        self.assertEqual(report["counts"]["expired_rights"], 1)

    def test_disabled_news_and_sources_are_not_reported(self):
        past = (self.now - timedelta(days=1)).isoformat()
        self.add("INSERT INTO news_sources VALUES(?,?,?,?,?)",
                 ("s1", "Publisher", "example.org", past, 0))
        self.add("INSERT INTO news VALUES(?,?)", ("n1", 0))
        self.add("INSERT INTO news_items VALUES(?,?,?)", ("n1", "വാർത്ത", past))
        report = build_report(self.database, 14, self.now.isoformat())
        self.assertTrue(report["ok"])
        self.assertEqual(report["counts"]["expired_source_reviews"], 0)
        self.assertEqual(report["counts"]["expired_news"], 0)

    def test_timezone_naive_expiry_fails_closed(self):
        self.add("INSERT INTO content_rights VALUES(?,?,?,?)",
                 ("r1", "a1", "2026-12-24T00:00:00", "approved"))
        report = build_report(self.database, 14, self.now.isoformat())
        self.assertFalse(report["ok"])
        self.assertEqual(report["error"], "timezone_missing_rights_timestamp")

    def test_missing_database_fails_closed(self):
        report = build_report(self.database.parent / "missing.sqlite3")
        self.assertFalse(report["ok"])
        self.assertEqual(report["error"], "database_missing")

    def test_read_only_does_not_create_or_mutate(self):
        before = self.database.stat().st_mtime_ns
        build_report(self.database, 14, self.now.isoformat())
        self.assertEqual(self.database.stat().st_mtime_ns, before)

    def test_invalid_window_rejected(self):
        self.assertFalse(build_report(self.database, -1)["ok"])
        self.assertFalse(build_report(self.database, 366)["ok"])


if __name__ == "__main__":
    unittest.main()
