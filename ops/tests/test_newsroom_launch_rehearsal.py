"""End-to-end, synthetic launch rehearsal for the read-only Part 7 release audit.

All timestamps and editorial records are fictional test fixtures. The tests never
fetch news, create audio, approve content, mutate schedules, or authorize playout.
"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "engine"))
sys.path.insert(0, str(ROOT / "ops"))

from automation import AutomationStore
from content_governance import ContentGovernanceStore
import newsroom_release_report
from newsroom_release_report import build_report


class LaunchRehearsalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.database = self.root / "rehearsal.sqlite3"
        self.media = self.root / "media"
        self.media.mkdir()
        AutomationStore(self.database, self.media)
        ContentGovernanceStore(self.database, self.media)
        self.now = "2026-12-26T04:25:00+00:00"
        self.start = "2026-12-26T10:00:00+05:30"
        self.end = "2026-12-26T10:10:00+05:30"
        self._insert_operational_news()
        self._insert_approved_governance()

    def connect(self):
        db = sqlite3.connect(self.database)
        db.row_factory = sqlite3.Row
        return db

    def _insert_operational_news(self):
        with self.connect() as db:
            db.execute(
                "INSERT INTO news(id,title,media_path,language,start_at,duration_seconds,enabled) "
                "VALUES(?,?,?,?,?,?,1)",
                ("story-001", "പരീക്ഷണ വാർത്ത", "bulletins/test.mp3", "ml", self.start, 600),
            )

    def _insert_approved_governance(self):
        with self.connect() as db:
            db.execute("""INSERT INTO content_assets
                (asset_id,asset_type,media_path,sha256,metadata_json,state,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?)""",
                ("asset-001", "news", "bulletins/test.mp3", "a" * 64, "{}", "approved",
                 "2026-12-26T04:00:00+00:00", "2026-12-26T04:00:00+00:00"))
            db.execute("""INSERT INTO news_sources
                (source_id,publisher,canonical_domain,official_url,source_type,
                 identity_verified,reuse_basis,attribution,reviewer,reviewed_at,
                 review_expires_at,enabled)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                ("source-001", "Test publisher", "example.test", "https://example.test/news",
                 "official", 1, "Synthetic test permission", "Test attribution", "source-reviewer",
                 "2026-12-26T03:00:00+00:00", "2026-12-27T00:00:00+00:00", 1))
            db.execute("""INSERT INTO news_items
                (news_id,asset_id,headline_ml,script_ml,source_id,source_url,
                 source_published_at,retrieved_at,evidence_ref,evidence_sha256,
                 editorial_status,editor,editorially_verified_at,audio_reviewed,
                 audio_reviewer,scheduled_start,scheduled_end,expires_at,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                ("story-001", "asset-001", "പരീക്ഷണ വാർത്ത", "ഇത് സാങ്കൽപ്പിക പരീക്ഷണമാണ്.",
                 "source-001", "https://example.test/news/1",
                 "2026-12-26T03:30:00+00:00", "2026-12-26T03:40:00+00:00",
                 "synthetic-fixture", "b" * 64, "approved", "editor-one",
                 "2026-12-26T03:50:00+00:00", 1, "audio-reviewer",
                 self.start, self.end, "2026-12-26T10:30:00+05:30",
                 "2026-12-26T03:45:00+00:00"))
            details = {
                "audio_reviewed": True, "audio_reviewer": "audio-reviewer",
                "scheduled_start": self.start, "scheduled_end": self.end,
            }
            db.execute("""INSERT INTO governance_audit
                (event_id,event_type,entity_id,actor,occurred_at,details_json)
                VALUES(?,?,?,?,?,?)""",
                ("event-001", "news.editorially_approved", "story-001", "editor-one",
                 "2026-12-26T03:51:00+00:00", json.dumps(details)))

    def report(self, at=None):
        return build_report(self.database, at=at or self.now)

    def test_missing_or_incomplete_database_schema_blocks_release(self):
        missing = build_report(self.root / "missing.sqlite3", at=self.now)
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["error"], "database_missing")
        self.assertFalse(missing["broadcast_authorized"])
        empty_database = self.root / "empty.sqlite3"
        sqlite3.connect(empty_database).close()
        incomplete = build_report(empty_database, at=self.now)
        self.assertFalse(incomplete["ok"])
        self.assertEqual(incomplete["error"], "news_playout_schema_unavailable")
        self.assertFalse(incomplete["broadcast_authorized"])

    def test_valid_future_bulletin_is_clear_but_not_authorized(self):
        report = self.report()
        self.assertTrue(report["ok"])
        self.assertEqual(report["summary"]["scheduled"], 1)
        self.assertFalse(report["broadcast_authorized"])

    def test_due_bulletin_is_pending_not_broadcast_confirmed(self):
        report = self.report(at="2026-12-26T04:35:00+00:00")
        self.assertTrue(report["ok"])
        self.assertEqual(report["summary"]["due_or_pending"], 1)
        self.assertEqual(report["items"][0]["playout_state"], "not_attempted")
        self.assertFalse(report["broadcast_authorized"])

    def test_missing_part5_record_blocks_release(self):
        with self.connect() as db:
            db.execute("DELETE FROM news_items WHERE news_id='story-001'")
        report = self.report()
        self.assertFalse(report["ok"])
        self.assertIn("news_governance_approval_missing", report["items"][0]["blockers"])

    def test_media_path_mismatch_blocks_release(self):
        with self.connect() as db:
            db.execute("UPDATE news SET media_path='bulletins/other.mp3' WHERE id='story-001'")
        report = self.report()
        self.assertFalse(report["ok"])
        self.assertIn("operational_news_media_differs_from_approved_asset",
                      report["items"][0]["blockers"])

    def test_wrong_bulletin_duration_blocks_release(self):
        with self.connect() as db:
            db.execute("UPDATE news SET duration_seconds=599 WHERE id='story-001'")
        report = self.report()
        self.assertFalse(report["ok"])
        self.assertEqual(report["items"][0]["state"], "invalid_schedule")

    def test_terminal_playout_failure_blocks_release(self):
        with self.connect() as db:
            db.execute("""INSERT INTO news_play_state(news_id,status,attempts,last_error)
                          VALUES('story-001','failed',1,'synthetic failure')""")
        report = self.report()
        self.assertFalse(report["ok"])
        self.assertEqual(report["summary"]["failed"], 1)

    def test_completed_playout_is_not_public_broadcast_proof(self):
        with self.connect() as db:
            db.execute("""INSERT INTO news_play_state(news_id,status,attempts,completed_at)
                          VALUES('story-001','completed',1,'2026-12-26T04:38:00+00:00')""")
        report = self.report(at="2026-12-26T04:50:00+00:00")
        self.assertTrue(report["ok"])
        self.assertEqual(report["summary"]["playout_completed"], 1)
        self.assertFalse(report["broadcast_authorized"])
        self.assertTrue(any("public listener decoding" in item for item in report["limitations"]))

    def test_expired_unconfirmed_slot_is_blocked(self):
        report = self.report(at="2026-12-26T04:50:00+00:00")
        self.assertFalse(report["ok"])
        self.assertEqual(report["summary"]["missed_or_unconfirmed"], 1)

    def test_editor_and_audio_reviewer_must_be_independent(self):
        with self.connect() as db:
            db.execute("UPDATE news_items SET audio_reviewer='editor-one' WHERE news_id='story-001'")
        report = self.report()
        self.assertFalse(report["ok"])
        self.assertIn("news_editor_and_audio_reviewer_must_be_independent",
                      report["items"][0]["blockers"])

    def test_source_permission_expiry_blocks_release(self):
        with self.connect() as db:
            db.execute("UPDATE news_sources SET review_expires_at='2026-12-26T04:00:00+00:00' "
                       "WHERE source_id='source-001'")
        report = self.report()
        self.assertFalse(report["ok"])
        self.assertIn("news_source_review_expired", report["items"][0]["blockers"])


    def test_report_output_replaces_symlink_without_touching_target(self):
        victim = self.root / "victim.json"
        victim.write_text("preserve-this-target", encoding="utf-8")
        output = self.root / "report.json"
        output.symlink_to(victim)
        with patch.object(sys, "argv", [
            "newsroom_release_report", "--database", str(self.database),
            "--output", str(output),
        ]), patch.object(newsroom_release_report, "build_report", return_value={"ok": True}):
            self.assertEqual(newsroom_release_report.main(), 0)
        self.assertEqual(victim.read_text(encoding="utf-8"), "preserve-this-target")
        self.assertFalse(output.is_symlink())
        self.assertEqual(json.loads(output.read_text(encoding="utf-8")), {"ok": True})
        self.assertEqual(os.stat(output).st_mode & 0o777, 0o600)

    def test_report_output_rejects_symlinked_parent_directory(self):
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(outside))
        victim = outside / "report.json"
        parent_link = self.root / "linked-parent"
        parent_link.symlink_to(outside, target_is_directory=True)
        output = parent_link / "report.json"
        with patch.object(sys, "argv", [
            "newsroom_release_report", "--database", str(self.database),
            "--output", str(output),
        ]), patch.object(newsroom_release_report, "build_report", return_value={"ok": True}):
            with self.assertRaises(SystemExit) as raised:
                newsroom_release_report.main()
        self.assertEqual(raised.exception.code, 2)
        self.assertFalse(victim.exists())


if __name__ == "__main__":
    unittest.main()
