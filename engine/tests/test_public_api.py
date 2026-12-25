import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from automation import AutomationStore
from public_api import dispatch_public
from recurring import RecurringScheduleStore


class PublicApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.store = AutomationStore(root / "automation.sqlite3", root / "media")
        self.recurring = RecurringScheduleStore(self.store.database)

    def tearDown(self):
        self.tmp.cleanup()

    def test_schedule_allowlists_fields_and_expands_recurring(self):
        self.store.add_programme(
            "Morning Mix", "2026-12-21T02:30:00+00:00",
            "2026-12-21T03:30:00+00:00", "Asia/Kolkata"
        )
        self.recurring.create(
            "Weekly Drive", 0, "09:00", "10:00", "Asia/Kolkata",
            "2026-12-01", "2027-01-31"
        )
        status, payload = dispatch_public(
            "GET",
            "/api/public/schedule?from=2026-12-21T00:00:00%2B05:30&to=2026-12-22T00:00:00%2B05:30",
            self.store, self.recurring
        )
        self.assertEqual(status, 200)
        self.assertEqual([x["title"] for x in payload["items"]], ["Morning Mix", "Weekly Drive"])
        self.assertEqual(payload["items"][0]["timezone"], "Asia/Kolkata")
        self.assertEqual(payload["items"][0]["start_at"], "2026-12-21T08:00:00+05:30")
        self.assertEqual(payload["items"][0]["end_at"], "2026-12-21T09:00:00+05:30")
        self.assertNotIn("playlist_id", payload["items"][0])
        self.assertNotIn("enabled", payload["items"][0])

    def test_news_is_malayalam_and_hides_media_paths(self):
        media = self.store.media_root / "bulletin.mp3"
        media.parent.mkdir(parents=True, exist_ok=True)
        media.write_bytes(b"fixture")
        self.store.add_news(
            "മലയാളം വാർത്ത", "bulletin.mp3", "2026-12-21T03:00:00+00:00", 600
        )
        status, payload = dispatch_public(
            "GET",
            "/api/public/news?from=2026-12-21T00:00:00%2B05:30&to=2026-12-22T00:00:00%2B05:30",
            self.store, self.recurring
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["items"]), 1)
        self.assertEqual(payload["items"][0]["language"], "ml")
        self.assertEqual(payload["items"][0]["timezone"], "Asia/Kolkata")
        self.assertEqual(payload["items"][0]["start_at"], "2026-12-21T08:30:00+05:30")
        self.assertEqual(payload["items"][0]["end_at"], "2026-12-21T08:40:00+05:30")
        self.assertNotIn("media_path", payload["items"][0])
        self.assertNotIn("path", payload["items"][0])

    def test_required_and_bounded_window(self):
        self.assertEqual(dispatch_public("GET", "/api/public/news", self.store, self.recurring)[0], 400)
        status, _ = dispatch_public(
            "GET",
            "/api/public/news?from=2026-12-01T00:00:00%2B05:30&to=2027-01-01T00:00:00%2B05:30",
            self.store, self.recurring
        )
        self.assertEqual(status, 400)

    def test_only_get_is_supported(self):
        status, payload = dispatch_public(
            "POST",
            "/api/public/news?from=2026-12-21T00:00:00%2B05:30&to=2026-12-22T00:00:00%2B05:30",
            self.store, self.recurring
        )
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"], "public route not found")


if __name__ == "__main__":
    unittest.main()
