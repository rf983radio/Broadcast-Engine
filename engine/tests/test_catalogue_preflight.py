import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from catalogue_preflight import run_preflight
from automation import AutomationStore


class CataloguePreflightTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root = base / "media"
        self.root.mkdir()
        (self.root / "song.mp3").write_bytes(b"fixture")
        (self.root / "news.mp3").write_bytes(b"fixture")
        (self.root / "intro.mp3").write_bytes(b"fixture")
        self.db = base / "automation.sqlite3"
        with sqlite3.connect(self.db) as connection:
            connection.executescript("""
                CREATE TABLE tracks(
                    id TEXT PRIMARY KEY, language TEXT, path TEXT,
                    duration_seconds INTEGER, enabled INTEGER
                );
                CREATE TABLE news(
                    id TEXT PRIMARY KEY, language TEXT, media_path TEXT,
                    duration_seconds INTEGER, enabled INTEGER
                );
                INSERT INTO tracks VALUES('track-1','ml','song.mp3',180,1);
                INSERT INTO news VALUES('news-1','ml','news.mp3',600,1);
            """)

    def tearDown(self):
        self.tmp.cleanup()

    @patch("catalogue_preflight.inspect_media")
    def test_scans_enabled_music_news_and_optional_intro(self, inspect):
        inspect.return_value = {
            "ok": True, "codec": "mp3", "duration_seconds": 180.0,
            "full_decode": True,
        }
        report = run_preflight(self.db, self.root, intro_path="intro.mp3")
        self.assertTrue(report["ok"])
        self.assertEqual(report["summary"]["total"], 3)
        self.assertEqual(report["summary"]["music"], 1)
        self.assertEqual(report["summary"]["news"], 1)
        self.assertTrue(all(row["ok"] for row in report["assets"]))
        self.assertEqual(inspect.call_count, 3)
        self.assertTrue(all(call.kwargs["full_decode"] for call in inspect.call_args_list))

    @patch("catalogue_preflight.inspect_media")
    def test_news_requires_malayalam_and_ten_minute_catalogue_duration(self, inspect):
        with sqlite3.connect(self.db) as connection:
            connection.execute("UPDATE news SET duration_seconds=599")
        report = run_preflight(self.db, self.root)
        self.assertFalse(report["ok"])
        self.assertEqual(report["assets"][1]["reason"],
                         "asset_path_or_catalogue_invalid")
        inspect.assert_called_once()

    def test_news_duration_rejects_fractional_seconds_in_catalogue(self):
        with sqlite3.connect(self.db) as connection:
            connection.execute("UPDATE news SET duration_seconds=600.9")
        with patch("catalogue_preflight.inspect_media") as inspect:
            report = run_preflight(self.db, self.root)
        self.assertFalse(report["ok"])
        self.assertEqual(report["assets"][1]["reason"],
                         "asset_path_or_catalogue_invalid")
        inspect.assert_called_once()

    def test_decode_timeout_must_be_finite_and_positive(self):
        for timeout in (0, -1, float("inf"), float("nan"), True):
            with self.subTest(timeout=timeout), self.assertRaisesRegex(
                    ValueError, "decode_timeout must be a finite positive number"):
                run_preflight(self.db, self.root, decode_timeout=timeout)

    @patch("catalogue_preflight.inspect_media")
    def test_media_failure_fails_closed_and_report_contains_no_paths(self, inspect):
        inspect.return_value = {"ok": False, "reason": "full_decode_failed"}
        report = run_preflight(self.db, self.root)
        self.assertFalse(report["ok"])
        self.assertEqual(report["summary"]["invalid"], 2)
        self.assertNotIn(str(self.root), str(report))
        self.assertNotIn(str(self.db), str(report))

    def test_path_traversal_is_rejected_without_following_outside_root(self):
        outside = Path(self.tmp.name) / "outside.mp3"
        outside.write_bytes(b"fixture")
        with sqlite3.connect(self.db) as connection:
            connection.execute("UPDATE tracks SET path='../outside.mp3'")
        with patch("catalogue_preflight.inspect_media") as inspect:
            report = run_preflight(self.db, self.root)
        self.assertFalse(report["ok"])
        inspect.assert_called_once()

    def test_symlink_asset_is_rejected(self):
        link = self.root / "linked.mp3"
        link.symlink_to(self.root / "song.mp3")
        with sqlite3.connect(self.db) as connection:
            connection.execute("UPDATE tracks SET path='linked.mp3'")
        with patch("catalogue_preflight.inspect_media") as inspect:
            report = run_preflight(self.db, self.root)
        self.assertFalse(report["ok"])
        inspect.assert_called_once()

    def test_database_is_not_modified(self):
        before = self.db.read_bytes()
        with patch("catalogue_preflight.inspect_media", return_value={
            "ok": True, "codec": "mp3", "duration_seconds": 180,
            "full_decode": True,
        }):
            run_preflight(self.db, self.root)
        self.assertEqual(self.db.read_bytes(), before)

    def test_missing_database_fails_closed_without_leaking_path(self):
        report = run_preflight(self.db.parent / "missing.sqlite3", self.root)
        self.assertFalse(report["ok"])
        self.assertEqual(report["assets"][0]["reason"], "database_missing")
        self.assertNotIn(str(self.db.parent), str(report))


    @patch("catalogue_preflight.inspect_media")
    def test_reads_the_real_automation_store_schema(self, inspect):
        base = Path(self.tmp.name) / "real-schema"
        media = base / "media"
        media.mkdir(parents=True)
        (media / "track.mp3").write_bytes(b"fixture")
        (media / "bulletin.mp3").write_bytes(b"fixture")
        store = AutomationStore(base / "automation.sqlite3", media)
        store.add_track("Malayalam song", "Fixture artist", "ml", "film",
                        "track.mp3", 180, track_id="real-track")
        store.add_news("Malayalam bulletin", "bulletin.mp3",
                       "2026-12-26T18:00:00+05:30", 600, news_id="real-news")
        inspect.return_value = {
            "ok": True, "codec": "mp3", "duration_seconds": 600.0,
            "full_decode": True,
        }
        report = run_preflight(base / "automation.sqlite3", media)
        self.assertTrue(report["ok"])
        self.assertEqual(report["summary"]["music"], 1)
        self.assertEqual(report["summary"]["news"], 1)
        self.assertEqual({row["id"] for row in report["assets"]},
                         {"real-track", "real-news"})
        self.assertEqual(inspect.call_count, 2)

    @patch("catalogue_preflight.inspect_media")
    def test_empty_enabled_catalogue_fails_closed(self, inspect):
        with sqlite3.connect(self.db) as connection:
            connection.execute("UPDATE tracks SET enabled=0")
            connection.execute("UPDATE news SET enabled=0")
        report = run_preflight(self.db, self.root)
        self.assertFalse(report["ok"])
        self.assertEqual(report["summary"]["total"], 0)
        inspect.assert_not_called()

if __name__ == "__main__":
    unittest.main()
