import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from automation import AutomationStore
from automation_admin import list_playlists, schedule_report


class AutomationAdminTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        media = root / "media"
        media.mkdir()
        (media / "song.mp3").write_bytes(b"fixture")
        self.store = AutomationStore(root / "db.sqlite3", media)
        track = self.store.add_track("Song", "Artist", "en", "pop", "song.mp3", 180)
        self.playlist_id = self.store.create_playlist("Rotation", [track.id])

    def tearDown(self):
        self.tmp.cleanup()

    def test_playlist_operational_summary(self):
        result = list_playlists(self.store)
        self.assertEqual(result[0]["name"], "Rotation")
        self.assertEqual(result[0]["track_count"], 1)
        self.assertEqual(result[0]["duration_seconds"], 180)

    def test_schedule_reports_programme_overlap(self):
        self.store.add_programme(
            "Morning", "2026-12-20T09:00:00+05:30",
            "2026-12-20T11:00:00+05:30", "Asia/Kolkata", self.playlist_id
        )
        self.store.add_programme(
            "Special", "2026-12-20T10:00:00+05:30",
            "2026-12-20T12:00:00+05:30", "Asia/Kolkata", self.playlist_id
        )
        report = schedule_report(
            self.store, "2026-12-20T08:00:00+05:30",
            "2026-12-20T13:00:00+05:30"
        )
        self.assertEqual(report["counts"]["programmes"], 2)
        self.assertEqual(report["counts"]["conflicts"], 1)
        self.assertEqual(report["conflicts"][0]["type"], "overlapping_programmes")

    def test_schedule_rejects_invalid_range(self):
        with self.assertRaises(ValueError):
            schedule_report(
                self.store, "2026-12-20T12:00:00+05:30",
                "2026-12-20T10:00:00+05:30"
            )


if __name__ == "__main__":
    unittest.main()
