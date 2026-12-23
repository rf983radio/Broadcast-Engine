import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from automation import AutomationError, AutomationStore
from audit_integrity import verify_audit_chain
from automation_admin import (
    delete_resource, list_audit, list_playlists, update_news,
    update_playlist, update_programme, update_track,
)


class AutomationAdminTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        media = root / "media"
        media.mkdir()
        (media / "song.mp3").write_bytes(b"fixture")
        (media / "bulletin.mp3").write_bytes(b"fixture-news")
        self.store = AutomationStore(root / "db.sqlite3", media)
        track = self.store.add_track("Song", "Artist", "en", "pop", "song.mp3", 180)
        self.track_id = track.id
        self.playlist_id = self.store.create_playlist("Rotation", [track.id])
        self.programme_id = self.store.add_programme(
            "Morning", "2026-12-20T09:00:00+05:30",
            "2026-12-20T11:00:00+05:30", "Asia/Kolkata", self.playlist_id
        )
        self.news_id = self.store.add_news(
            "Bulletin", "bulletin.mp3", "2026-12-20T10:00:00+05:30", 600
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_operations_roll_back_when_audit_append_fails(self):
        from unittest.mock import patch
        from audit_integrity import ensure_audit_chain
        ensure_audit_chain(self.store)
        extra = self.store.media_root / "extra.mp3"
        extra.write_bytes(b"extra-track")
        operations = [
            lambda: self.store.add_track("Extra", "Artist", "ml", "film", "extra.mp3", 120,
                                         audit_event=("create", "track", {})),
            lambda: self.store.create_playlist("Extra playlist", [self.track_id],
                                               audit_event=("create", "playlist", {})),
            lambda: self.store.add_programme("Extra show", "2026-12-21T09:00:00+05:30",
                "2026-12-21T10:00:00+05:30", "Asia/Kolkata", self.playlist_id,
                audit_event=("create", "programme", {})),
            lambda: self.store.add_news("Extra bulletin", "bulletin.mp3",
                "2026-12-21T10:00:00+05:30", 600,
                audit_event=("create", "news", {})),
        ]
        for operation in operations:
            with self.subTest(operation=operation):
                with patch("audit_integrity.append_audit_in_transaction",
                           side_effect=RuntimeError("audit unavailable")):
                    with self.assertRaisesRegex(RuntimeError, "audit unavailable"):
                        operation()
        with self.store._connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM tracks").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM playlists").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM programmes").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM news").fetchone()[0], 1)
        self.assertTrue(verify_audit_chain(self.store)["valid"])

    def test_playlist_operational_summary(self):
        result = list_playlists(self.store)
        self.assertEqual(result[0]["name"], "Rotation")
        self.assertEqual(result[0]["track_count"], 1)
        self.assertEqual(result[0]["duration_seconds"], 180)

    def test_schedule_reports_programme_overlap(self):
        self.store.add_programme(
            "Special", "2026-12-20T10:00:00+05:30",
            "2026-12-20T12:00:00+05:30", "Asia/Kolkata", self.playlist_id
        )
        from automation_admin import schedule_report
        report = schedule_report(
            self.store, "2026-12-20T08:00:00+05:30",
            "2026-12-20T13:00:00+05:30"
        )
        self.assertEqual(report["counts"]["programmes"], 2)
        self.assertEqual(report["counts"]["conflicts"], 1)

    def test_track_update_and_disable(self):
        item = update_track(self.store, self.track_id, {"title": "Updated", "enabled": False})
        self.assertEqual(item["title"], "Updated")
        self.assertFalse(item["enabled"])
        self.assertEqual(self.store.list_tracks(), [])


    def test_mutation_rolls_back_when_audit_append_fails(self):
        from unittest.mock import patch
        with patch("automation_admin.append_audit_in_transaction",
                   side_effect=RuntimeError("audit store unavailable")):
            with self.assertRaisesRegex(RuntimeError, "audit store unavailable"):
                update_track(self.store, self.track_id, {"title": "Must not commit"})
        track = self.store.list_tracks(enabled_only=False)[0]
        self.assertEqual(track.title, "Song")
        self.assertTrue(verify_audit_chain(self.store)["valid"])

    def test_playlist_track_order_can_be_replaced(self):
        second = self.store.add_track("Second", "Artist", "ml", "film", "bulletin.mp3", 90)
        item = update_playlist(self.store, self.playlist_id, {
            "name": "Evening Mix", "track_ids": [second.id, self.track_id]
        })
        self.assertEqual(item["name"], "Evening Mix")
        self.assertEqual([x.id for x in self.store.playlist_tracks(self.playlist_id)],
                         [second.id, self.track_id])

    def test_programme_can_be_disabled(self):
        item = update_programme(self.store, self.programme_id, {"enabled": False})
        self.assertFalse(item["enabled"])

    def test_news_update_preserves_malayalam_and_bulletin_schedule_rules(self):
        item = update_news(self.store, self.news_id, {"title": "പുതിയ വാർത്ത"})
        self.assertEqual(item["language"], "ml")
        with self.assertRaises(AutomationError):
            update_news(self.store, self.news_id, {"language": "en"})
        with self.assertRaisesRegex(AutomationError, "exactly 600 seconds"):
            update_news(self.store, self.news_id, {"duration_seconds": 300})
        with self.assertRaisesRegex(AutomationError, "at :00 or :30"):
            update_news(self.store, self.news_id, {"start_at": "2026-12-20T10:15:00+05:30"})

    def test_delete_and_audit_history(self):
        delete_resource(self.store, "news", self.news_id)
        self.assertEqual(self.store._connect().execute(
            "SELECT COUNT(*) FROM news WHERE id=?", (self.news_id,)
        ).fetchone()[0], 0)
        events = list_audit(self.store)
        self.assertEqual(events[0]["action"], "delete")
        self.assertEqual(events[0]["resource"], "news")

    def test_playlist_delete_is_rejected_when_scheduled(self):
        with self.assertRaises(AutomationError):
            delete_resource(self.store, "playlist", self.playlist_id)

    def test_schedule_rejects_invalid_range(self):
        from automation_admin import schedule_report
        with self.assertRaises(AutomationError):
            schedule_report(
                self.store, "2026-12-20T12:00:00+05:30",
                "2026-12-20T10:00:00+05:30"
            )


    def test_audit_chain_verifies_and_detects_tampering(self):
        from automation_admin import _audit
        _audit(self.store, "test", "track", self.track_id, {"fields": ["title"]})
        report = verify_audit_chain(self.store)
        self.assertTrue(report["valid"])
        self.assertEqual(report["entries"], 1)
        with self.store._connect() as db:
            db.execute("UPDATE operator_audit SET details_json='not-json' WHERE id=1")
        damaged = verify_audit_chain(self.store)
        self.assertFalse(damaged["valid"])
        self.assertEqual(damaged["first_invalid_id"], 1)
        self.assertEqual(list_audit(self.store)[0]["details"]["integrity_error"], "malformed_details_json")

    def test_legacy_audit_rows_are_backfilled_once(self):
        from automation_admin import _audit
        _audit(self.store, "legacy", "track", self.track_id, {"fields": ["artist"]})
        with self.store._connect() as db:
            db.execute("DROP TABLE operator_audit_chain")
            db.execute("DROP TABLE operator_audit_chain_meta")
            db.execute("INSERT INTO operator_audit(at,action,resource,resource_id,details_json) VALUES(?,?,?,?,?)",
                       ("2026-12-20T00:00:00+00:00", "legacy", "track", self.track_id, "{}"))
        report = verify_audit_chain(self.store)
        self.assertTrue(report["valid"])
        self.assertEqual(report["entries"], 2)

    def test_append_refuses_to_extend_tampered_chain(self):
        from automation_admin import _audit
        _audit(self.store, "test", "track", self.track_id, {"fields": ["title"]})
        with self.store._connect() as db:
            db.execute("UPDATE operator_audit SET action='rewritten' WHERE id=1")
        with self.assertRaises(RuntimeError):
            _audit(self.store, "test", "track", self.track_id, {"fields": ["artist"]})

if __name__ == "__main__":
    unittest.main()
