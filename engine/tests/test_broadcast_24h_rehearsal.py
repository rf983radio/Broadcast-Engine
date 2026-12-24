import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ops"))

from broadcast_24h_rehearsal import run_rehearsal
from automation import AutomationError


class Broadcast24HourRehearsalTests(unittest.TestCase):
    def test_full_day_news_intro_and_music_cycle(self):
        report = run_rehearsal(datetime(2026, 12, 26, 0, 0, tzinfo=ZoneInfo("Asia/Kolkata")))
        self.assertTrue(report["scheduler_rehearsal_pass"])
        self.assertEqual(report["news_decisions"], 48)
        self.assertEqual(report["intro_slots"], 96)
        self.assertEqual(report["music_resumptions"], 96)
        self.assertEqual(report["synthetic_languages"], ["ml", "ta", "hi", "en", "te"])
        self.assertEqual(set(report["music_language_counts"]), set(report["synthetic_languages"]))
        self.assertEqual(sum(report["music_language_counts"].values()), 96)
        self.assertTrue(all(count > 0 for count in report["music_language_counts"].values()))
        self.assertEqual(report["music_selection_seed"], 98326)

    def test_multilingual_selection_counts_are_reproducible(self):
        start = datetime(2026, 12, 26, 0, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
        first = run_rehearsal(start)
        second = run_rehearsal(start)
        self.assertEqual(first["music_language_counts"], second["music_language_counts"])
        self.assertEqual(report["rehearsal"], "synthetic-only")

    def test_rejects_naive_start(self):
        with self.assertRaisesRegex(AutomationError, "timezone offset"):
            run_rehearsal(datetime(2026, 12, 26, 0, 0))

    def test_rejects_non_midnight_start(self):
        with self.assertRaisesRegex(AutomationError, "midnight"):
            run_rehearsal(datetime(2026, 12, 26, 0, 15, tzinfo=timezone.utc))


if __name__ == "__main__":
    unittest.main()
