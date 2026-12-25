import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from catalogue_intelligence import audit_catalogue


class CatalogueIntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.media = self.root / "media"
        self.media.mkdir()
        self.database = self.root / "automation.sqlite3"
        with sqlite3.connect(self.database) as db:
            db.executescript("""
                CREATE TABLE tracks(
                    id TEXT PRIMARY KEY,title TEXT,artist TEXT,language TEXT,category TEXT,
                    path TEXT,duration_seconds INTEGER,enabled INTEGER);
                CREATE TABLE news(
                    id TEXT PRIMARY KEY,title TEXT,media_path TEXT,language TEXT,
                    duration_seconds INTEGER,enabled INTEGER);
                CREATE TABLE playlists(id TEXT PRIMARY KEY,name TEXT);
                CREATE TABLE playlist_tracks(playlist_id TEXT,track_id TEXT);
            """)

    def tearDown(self):
        self.temp.cleanup()

    def add_track(self, path="song.mp3", duration=120, track_id="track-1"):
        with sqlite3.connect(self.database) as db:
            db.execute("INSERT INTO tracks VALUES(?,?,?,?,?,?,?,?)",
                       (track_id, "Song", "Artist", "ml", "music", path, duration, 1))

    def test_catalogue_media_is_probed_and_hash_reported(self):
        audio = self.media / "song.mp3"
        audio.write_bytes(b"audio")
        self.add_track()
        with patch("catalogue_intelligence.inspect_file", return_value={
            "path": "song.mp3", "ok": True, "duration_seconds": 120.0,
            "codec": "mp3", "sample_rate": 44100, "channels": 2, "error": None,
        }):
            report = audit_catalogue(self.database, self.media)
        self.assertTrue(report["ok"])
        self.assertEqual(report["summary"]["decoded"], 1)
        self.assertEqual(len(report["files"][0]["sha256"]), 64)

    def test_missing_catalogue_reference_is_error(self):
        self.add_track("missing.mp3")
        with patch("catalogue_intelligence.inspect_file"):
            report = audit_catalogue(self.database, self.media)
        self.assertFalse(report["ok"])
        self.assertIn("missing_catalogue_media", [x["code"] for x in report["findings"]])

    def test_path_traversal_is_rejected(self):
        self.add_track("../outside.mp3")
        report = audit_catalogue(self.database, self.media)
        self.assertFalse(report["ok"])
        self.assertIn("unsafe_track_path", [x["code"] for x in report["findings"]])

    def test_safe_dot_segments_match_the_inventory_path(self):
        (self.media / "song.mp3").write_bytes(b"audio")
        self.add_track("./folder/../song.mp3")
        with patch("catalogue_intelligence.inspect_file", return_value={
            "path": "song.mp3", "ok": True, "duration_seconds": 120.0
        }):
            report = audit_catalogue(self.database, self.media)
        self.assertEqual(report["summary"]["orphan_files"], 0)

    def test_decoder_error_does_not_leak_absolute_media_root(self):
        (self.media / "broken.mp3").write_bytes(b"bad")
        self.add_track("broken.mp3")
        with patch("catalogue_intelligence.inspect_file", return_value={
            "path": "broken.mp3", "ok": False, "error": "absolute path leaked"
        }):
            report = audit_catalogue(self.database, self.media)
        self.assertNotIn(str(self.root), str(report))

    def test_identical_files_are_reported_without_deletion(self):
        (self.media / "a.mp3").write_bytes(b"same")
        (self.media / "b.mp3").write_bytes(b"same")
        with patch("catalogue_intelligence.inspect_file", side_effect=lambda p, r, t: {
            "path": p.relative_to(r).as_posix(), "ok": True, "duration_seconds": 10.0
        }):
            report = audit_catalogue(self.database, self.media)
        self.assertEqual(report["summary"]["duplicate_groups"], 1)
        self.assertEqual(report["summary"]["orphan_files"], 2)
        self.assertEqual((self.media / "a.mp3").read_bytes(), b"same")

    def test_media_changed_during_decode_and_hash_is_rejected(self):
        audio = self.media / "song.mp3"
        audio.write_bytes(b"audio-before")
        self.add_track()

        def mutate_during_probe(path, root, timeout):
            path.write_bytes(b"audio-after-with-different-size")
            return {
                "path": "song.mp3", "ok": True, "duration_seconds": 120.0,
                "codec": "mp3", "sample_rate": 44100, "channels": 2,
            }

        with patch("catalogue_intelligence.inspect_file", side_effect=mutate_during_probe):
            report = audit_catalogue(self.database, self.media)
        self.assertFalse(report["ok"])
        self.assertEqual(report["summary"]["decode_failed"], 1)
        self.assertIn("media_changed_during_audit", [x["code"] for x in report["findings"]])
        self.assertNotIn("sha256", report["files"][0])

    def test_duration_mismatch_is_warning_not_corruption(self):
        (self.media / "song.mp3").write_bytes(b"audio")
        self.add_track(duration=180)
        with patch("catalogue_intelligence.inspect_file", return_value={
            "path": "song.mp3", "ok": True, "duration_seconds": 120.0
        }):
            report = audit_catalogue(self.database, self.media)
        self.assertTrue(report["ok"])
        self.assertIn("track_duration_mismatch", [x["code"] for x in report["findings"]])

    def test_orphan_and_empty_playlist_are_reported(self):
        (self.media / "unused.mp3").write_bytes(b"unused")
        with sqlite3.connect(self.database) as db:
            db.execute("INSERT INTO playlists VALUES('p1','Empty')")
        with patch("catalogue_intelligence.inspect_file", return_value={
            "path": "unused.mp3", "ok": True, "duration_seconds": 20.0
        }):
            report = audit_catalogue(self.database, self.media)
        self.assertEqual(report["summary"]["orphan_files"], 1)
        self.assertEqual(report["summary"]["empty_playlists"], 1)

    def test_news_language_must_be_malayalam(self):
        audio = self.media / "news.mp3"
        audio.write_bytes(b"news")
        with sqlite3.connect(self.database) as db:
            db.execute("INSERT INTO news VALUES(?,?,?,?,?,?)",
                       ("n1", "Bulletin", "news.mp3", "en", 60, 1))
        with patch("catalogue_intelligence.inspect_file", return_value={
            "path": "news.mp3", "ok": True, "duration_seconds": 60.0
        }):
            report = audit_catalogue(self.database, self.media)
        self.assertFalse(report["ok"])
        self.assertIn("non_malayalam_news", [x["code"] for x in report["findings"]])

    def test_file_limit_fails_closed(self):
        for name in ("a.mp3", "b.mp3"):
            (self.media / name).write_bytes(b"x")
        with self.assertRaises(ValueError):
            audit_catalogue(self.database, self.media, max_files=1)

    def test_empty_media_root_and_invalid_limits(self):
        with self.assertRaises(ValueError):
            audit_catalogue(self.database, self.media, timeout=0)
        with self.assertRaises(ValueError):
            audit_catalogue(self.database, self.media, max_files=0)


if __name__ == "__main__":
    unittest.main()
