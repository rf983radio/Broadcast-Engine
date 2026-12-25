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
                CREATE TABLE content_assets(asset_id TEXT PRIMARY KEY,media_path TEXT);
                CREATE TABLE news_sources(source_id TEXT PRIMARY KEY,identity_verified INTEGER,enabled INTEGER,reuse_basis TEXT,review_expires_at TEXT);
                CREATE TABLE news_items(news_id TEXT PRIMARY KEY,headline_ml TEXT,source_published_at TEXT,retrieved_at TEXT,editorial_status TEXT,editor TEXT,editorially_verified_at TEXT,audio_reviewed INTEGER,audio_reviewer TEXT,scheduled_start TEXT,scheduled_end TEXT,expires_at TEXT,asset_id TEXT,source_id TEXT);
                CREATE TABLE governance_audit(event_id TEXT PRIMARY KEY,event_type TEXT,entity_id TEXT,actor TEXT,occurred_at TEXT,details_json TEXT);
            """)
    def tearDown(self):
        self.temp.cleanup()
    def add_programme(self, row):
        with sqlite3.connect(self.db) as db:
            db.execute("INSERT INTO programmes VALUES(?,?,?,?,?,1)", row)
    def add_news(self, row):
        with sqlite3.connect(self.db) as db:
            db.execute("INSERT INTO news VALUES(?,?,?,?,?,?,1)", row)

    def add_approved_news(self, news_id="n1", start="2026-12-23T08:30:00+05:30", end="2026-12-23T08:35:00+05:30", headline="വാർത്ത", media_path="news.mp3"):
        with sqlite3.connect(self.db) as db:
            db.execute("INSERT OR REPLACE INTO content_assets VALUES(?,?)", ("asset-" + news_id, media_path))
            db.execute("INSERT OR REPLACE INTO news_sources VALUES(?,1,1,?,?)",
                       ("source-" + news_id, "documented permission basis", "2027-01-01T00:00:00+00:00"))
            db.execute("INSERT OR REPLACE INTO news_items VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (news_id, headline, "2026-12-23T02:45:00+00:00", "2026-12-23T02:50:00+00:00",
                        "approved", "editor-one", "2026-12-23T02:55:00+00:00", 1, "audio-reviewer-two",
                        start, end, "2026-12-24T00:00:00+00:00", "asset-" + news_id, "source-" + news_id))
            db.execute("INSERT OR REPLACE INTO governance_audit VALUES(?,?,?,?,?,?)",
                       ("event-" + news_id, "news.editorially_approved", news_id, "editor-one",
                        "2026-12-23T02:58:00+00:00",
                        json.dumps({"audio_reviewed": True, "audio_reviewer": "audio-reviewer-two",
                                    "scheduled_start": start, "scheduled_end": end})))

    def test_clean_schedule_passes(self):
        self.add_programme(("p1", "Morning", "2026-12-23T08:00:00+05:30",
                            "2026-12-23T09:00:00+05:30", "Asia/Kolkata"))
        self.add_news(("n1", "വാർത്ത", "news.mp3", "ml",
                       "2026-12-23T08:30:00+05:30", 300))
        self.add_approved_news()
        report = audit_schedule(self.db, self.media, "2026-12-23T03:00:00+00:00")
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

    def test_operational_news_start_must_match_approved_window(self):
        self.add_news(("n1", "വാർത്ത", "news.mp3", "ml",
                       "2026-12-23T09:00:00+05:30", 300))
        self.add_approved_news()
        report = audit_schedule(self.db, self.media, "2026-12-23T03:00:00+00:00")
        self.assertFalse(report["ok"])
        self.assertIn("operational_news_start_differs_from_approved_window",
                      [item["reason"] for item in report["failures"]])

    def test_operational_news_duration_must_match_approved_window(self):
        self.add_news(("n1", "വാർത്ത", "news.mp3", "ml",
                       "2026-12-23T08:30:00+05:30", 600))
        self.add_approved_news()
        report = audit_schedule(self.db, self.media, "2026-12-23T03:00:00+00:00")
        self.assertFalse(report["ok"])
        self.assertIn("operational_news_duration_differs_from_approved_window",
                      [item["reason"] for item in report["failures"]])

    def test_missing_governance_approval_blocks_enabled_news(self):
        self.add_news(("n1", "വാർത്ത", "news.mp3", "ml",
                       "2026-12-23T08:30:00+05:30", 300))
        report = audit_schedule(self.db, self.media, "2026-12-23T03:00:00+00:00")
        self.assertFalse(report["ok"])
        self.assertIn("news_governance_approval_missing",
                      [item["reason"] for item in report["failures"]])

    def test_unreviewed_audio_blocks_enabled_news(self):
        self.add_news(("n1", "വാർത്ത", "news.mp3", "ml",
                       "2026-12-23T08:30:00+05:30", 300))
        self.add_approved_news()
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE news_items SET audio_reviewed=0 WHERE news_id='n1'")
        report = audit_schedule(self.db, self.media, "2026-12-23T03:00:00+00:00")
        self.assertFalse(report["ok"])
        self.assertIn("news_human_audio_review_missing",
                      [item["reason"] for item in report["failures"]])

    def test_missing_human_approval_audit_event_blocks_news(self):
        self.add_news(("n1", "വാർത്ത", "news.mp3", "ml",
                       "2026-12-23T08:30:00+05:30", 300))
        self.add_approved_news()
        with sqlite3.connect(self.db) as db:
            db.execute("DELETE FROM governance_audit WHERE entity_id='n1'")
        report = audit_schedule(self.db, self.media, "2026-12-23T03:00:00+00:00")
        self.assertFalse(report["ok"])
        self.assertIn("news_approval_audit_evidence_missing",
                      [item["reason"] for item in report["failures"]])

    def test_approval_audit_actor_must_match_editor(self):
        self.add_news(("n1", "വാർത്ത", "news.mp3", "ml",
                       "2026-12-23T08:30:00+05:30", 300))
        self.add_approved_news()
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE governance_audit SET actor='other-editor' WHERE entity_id='n1'")
        report = audit_schedule(self.db, self.media, "2026-12-23T03:00:00+00:00")
        self.assertFalse(report["ok"])
        self.assertIn("news_approval_audit_actor_mismatch",
                      [item["reason"] for item in report["failures"]])

    def test_source_review_expiry_must_cover_full_news_slot(self):
        self.add_news(("n1", "വാർത്ത", "news.mp3", "ml",
                       "2026-12-23T08:30:00+05:30", 300))
        self.add_approved_news()
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE news_sources SET review_expires_at=? WHERE source_id='source-n1'",
                       ("2026-12-23T03:02:00+00:00",))
        report = audit_schedule(self.db, self.media, "2026-12-23T03:00:00+00:00")
        self.assertFalse(report["ok"])
        self.assertIn("news_source_review_expires_before_or_during_scheduled_slot",
                      [item["reason"] for item in report["failures"]])

    def test_reviewed_headline_must_match_public_schedule_title(self):
        self.add_news(("n1", "വാർത്ത പുതിയത്", "news.mp3", "ml",
                       "2026-12-23T08:30:00+05:30", 300))
        self.add_approved_news()
        report = audit_schedule(self.db, self.media, "2026-12-23T03:00:00+00:00")
        self.assertFalse(report["ok"])
        self.assertIn("operational_news_headline_differs_from_reviewed_headline",
                      [item["reason"] for item in report["failures"]])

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
