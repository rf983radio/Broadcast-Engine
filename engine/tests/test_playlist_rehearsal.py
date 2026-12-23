import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from playlist_rehearsal import (
    RehearsalError, RehearsalTrack, load_playlist_read_only, simulate_rotation,
)


class PlaylistRehearsalTests(unittest.TestCase):
    def setUp(self):
        self.tracks = [
            RehearsalTrack("ml1", "Malayalam One", "Artist A", "ml", 180),
            RehearsalTrack("ta1", "Tamil One", "Artist B", "ta", 190),
            RehearsalTrack("hi1", "Hindi One", "Artist C", "hi", 200),
            RehearsalTrack("en1", "English One", "Artist D", "en", 210),
            RehearsalTrack("te1", "Telugu One", "Artist E", "te", 220),
            RehearsalTrack("ml2", "Malayalam Two", "Artist F", "ml", 175),
        ]

    def test_simulation_is_deterministic_for_same_seed(self):
        first = simulate_rotation(self.tracks, 120, seed=42)
        second = simulate_rotation(self.tracks, 120, seed=42)
        self.assertEqual(first["simulated_track_ids"], second["simulated_track_ids"])
        self.assertEqual(first["catalogue_sha256"], second["catalogue_sha256"])

    def test_cooldown_prevents_repeats_when_pool_is_large_enough(self):
        report = simulate_rotation(self.tracks, 30, cooldown_tracks=5, seed=8)
        played = report["simulated_track_ids"]
        self.assertTrue(all(played[i] not in played[max(0, i - 5):i]
                            for i in range(len(played))))
        self.assertEqual(report["track_cooldown_relaxations"], 0)

    def test_small_catalogue_relaxes_cooldown_and_reports_it(self):
        report = simulate_rotation(self.tracks[:2], 10, cooldown_tracks=5)
        self.assertGreater(report["track_cooldown_relaxations"], 0)
        self.assertEqual(report["unique_tracks_played"], 2)

    def test_zero_cooldown_allows_repeats_without_relaxation(self):
        report = simulate_rotation(self.tracks[:1], 5, cooldown_tracks=0)
        self.assertEqual(report["track_cooldown_relaxations"], 0)
        self.assertEqual(report["repeated_track_plays"], 4)

    def test_language_inventory_does_not_invent_quotas(self):
        report = simulate_rotation(self.tracks, 10)
        self.assertEqual(report["supported_language_inventory"],
                         {"ml": 2, "ta": 1, "hi": 1, "en": 1, "te": 1})
        self.assertIn("ml", report["language_counts"])
        self.assertTrue(any("no language quota" in warning.lower()
                            for warning in report["warnings"]))

    def test_empty_and_invalid_inputs_fail_closed(self):
        with self.assertRaises(RehearsalError):
            simulate_rotation([], 10)
        with self.assertRaises(RehearsalError):
            simulate_rotation(self.tracks, 0)
        with self.assertRaises(RehearsalError):
            simulate_rotation(self.tracks, 10, cooldown_tracks=-1)

    def test_read_only_loader_does_not_mutate_database(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "catalogue.sqlite3"
            with sqlite3.connect(db_path) as db:
                db.executescript("""
                    CREATE TABLE tracks(
                      id TEXT PRIMARY KEY, title TEXT, artist TEXT, language TEXT,
                      duration_seconds INTEGER, enabled INTEGER
                    );
                    CREATE TABLE playlist_tracks(
                      playlist_id TEXT, track_id TEXT, position INTEGER
                    );
                    INSERT INTO tracks VALUES('one','Song','Artist','ml',180,1);
                    INSERT INTO tracks VALUES('off','Disabled','Artist','en',180,0);
                    INSERT INTO playlist_tracks VALUES('p','one',0);
                    INSERT INTO playlist_tracks VALUES('p','off',1);
                """)
            before = db_path.read_bytes()
            loaded = load_playlist_read_only(db_path, "p")
            after = db_path.read_bytes()
            self.assertEqual([track.id for track in loaded], ["one"])
            self.assertEqual(before, after)

    def test_unknown_playlist_is_empty_then_rejected_by_simulation(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "catalogue.sqlite3"
            with sqlite3.connect(db_path) as db:
                db.executescript("""
                    CREATE TABLE tracks(
                      id TEXT PRIMARY KEY, title TEXT, artist TEXT, language TEXT,
                      duration_seconds INTEGER, enabled INTEGER
                    );
                    CREATE TABLE playlist_tracks(
                      playlist_id TEXT, track_id TEXT, position INTEGER
                    );
                """)
            self.assertEqual(load_playlist_read_only(db_path, "missing"), [])
            with self.assertRaises(RehearsalError):
                simulate_rotation([], 10)


if __name__ == "__main__":
    unittest.main()
