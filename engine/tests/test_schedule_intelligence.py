import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from automation import AutomationError, AutomationStore
from recurring import RecurringScheduleStore
from schedule_intelligence import analyze_schedule


class ScheduleIntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.media = self.root / "media"
        self.media.mkdir()
        (self.media / "news-a.mp3").write_bytes(b"news-a")
        (self.media / "news-b.mp3").write_bytes(b"news-b")
        self.store = AutomationStore(self.root / "automation.sqlite3", self.media)
        self.recurring = RecurringScheduleStore(self.root / "automation.sqlite3")

    def tearDown(self):
        self.tmp.cleanup()

    def seed(self):
        self.store.add_programme(
            "Sunday Magazine", "2026-12-27T09:00:00+05:30",
            "2026-12-27T11:00:00+05:30", "Asia/Kolkata")
        self.recurring.create(
            "Weekly Music Hour", 6, "10:00", "11:00", "Asia/Kolkata",
            "2026-12-01", "2027-01-31")
        # Seed legacy invalid records directly so the audit still proves it can
        # detect historic overlapping rows; normal add_news now rejects them.
        with self.store._connect() as db:
            db.execute("INSERT INTO news(id,title,media_path,language,start_at,duration_seconds) VALUES(?,?,?,?,?,?)",
                       ("legacy-a", "Malayalam Bulletin A", "news-a.mp3", "ml", "2026-12-27T10:15:00+05:30", 900))
            db.execute("INSERT INTO news(id,title,media_path,language,start_at,duration_seconds) VALUES(?,?,?,?,?,?)",
                       ("legacy-b", "Malayalam Bulletin B", "news-b.mp3", "ml", "2026-12-27T10:20:00+05:30", 600))

    def test_cross_layer_conflicts_and_planned_news_preemptions(self):
        self.seed()
        report = analyze_schedule(
            self.store, self.recurring,
            "2026-12-27T00:00:00+05:30", "2026-12-28T00:00:00+05:30")
        self.assertEqual(report["counts"]["programmes"], 1)
        self.assertEqual(report["counts"]["recurring_occurrences"], 1)
        self.assertEqual(report["counts"]["news_bulletins"], 2)
        self.assertTrue(any(x["type"] == "overlapping_programmes" for x in report["conflicts"]))
        self.assertTrue(any(x["type"] == "overlapping_news_bulletins" and
                            x["severity"] == "critical" for x in report["conflicts"]))
        self.assertEqual(len(report["notices"]), 4)
        self.assertEqual(report["counts"]["conflicts"], len(report["conflicts"]))
        self.assertEqual(report["counts"]["notices"], len(report["notices"]))
        self.assertNotIn("media_path", str(report))
        self.assertNotIn("news-a.mp3", str(report))

    def test_disabled_records_are_excluded(self):
        programme_id = self.store.add_programme(
            "Disabled Show", "2026-12-27T09:00:00+05:30",
            "2026-12-27T10:00:00+05:30", "Asia/Kolkata")
        from automation_admin import update_programme
        update_programme(self.store, programme_id, {"enabled": False})
        report = analyze_schedule(
            self.store, self.recurring,
            "2026-12-27T00:00:00+05:30", "2026-12-28T00:00:00+05:30")
        self.assertEqual(report["entries"], [])

    def test_timezone_offsets_are_normalised_and_range_is_bounded(self):
        self.store.add_programme(
            "UTC Show", "2026-12-27T03:30:00+00:00",
            "2026-12-27T04:30:00+00:00", "Asia/Kolkata")
        report = analyze_schedule(
            self.store, self.recurring,
            "2026-12-27T08:00:00+05:30", "2026-12-27T10:00:00+05:30")
        self.assertEqual(report["counts"]["programmes"], 1)
        self.assertEqual(report["entries"][0]["start_at"], "2026-12-27T03:30:00+00:00")
        with self.assertRaises(AutomationError):
            analyze_schedule(self.store, self.recurring,
                "2026-01-01T00:00:00+00:00", "2026-05-01T00:00:00+00:00")
        with self.assertRaises(AutomationError):
            analyze_schedule(self.store, self.recurring,
                "2026-12-28T00:00:00+00:00", "2026-12-27T00:00:00+00:00")

    def test_news_inside_programme_is_notice_not_conflict(self):
        self.store.add_programme(
            "Morning Show", "2026-12-27T09:00:00+05:30",
            "2026-12-27T11:00:00+05:30", "Asia/Kolkata")
        self.store.add_news(
            "Malayalam News", "news-a.mp3",
            "2026-12-27T10:00:00+05:30", 600, "ml")
        report = analyze_schedule(
            self.store, self.recurring,
            "2026-12-27T00:00:00+05:30", "2026-12-28T00:00:00+05:30")
        self.assertEqual(report["conflicts"], [])
        self.assertEqual(len(report["notices"]), 1)
        self.assertEqual(report["notices"][0]["type"], "scheduled_news_preemption")


if __name__ == "__main__":
    unittest.main()
