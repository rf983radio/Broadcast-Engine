"""Fixed-clock RF983 intro scheduling and news-priority regression tests."""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from automation import AutomationError, AutomationStore


class FixedClockIntroTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.media = self.root / "media"
        self.media.mkdir()
        (self.media / "rf983-intro.mp3").write_bytes(b"intro")
        (self.media / "bulletin.mp3").write_bytes(b"news")
        self.store = AutomationStore(self.root / "automation.sqlite3", self.media)

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def at(value):
        return datetime.fromisoformat(value)

    def intro(self, value):
        return self.store.intro_decision(self.at(value), "rf983-intro.mp3")

    def test_intro_is_due_at_all_four_fixed_quarter_hour_slots(self):
        for minute in ("00", "15", "30", "45"):
            with self.subTest(minute=minute):
                slot = f"2026-12-23T10:{minute}:00+05:30"
                decision = self.intro(slot)
                self.assertIsNotNone(decision)
                self.assertEqual(decision.kind, "intro")
                self.assertEqual(decision.item_id, slot)
                self.store.record_intro_slot(decision.item_id)
                self.assertIsNone(self.intro(slot))

    def test_news_has_priority_then_coincident_intro_plays_after_bulletin(self):
        self.store.add_news(
            "Malayalam bulletin", "bulletin.mp3",
            "2026-12-23T10:00:00+05:30", 600, news_id="news-1000",
        )
        self.assertIsNone(self.intro("2026-12-23T10:05:00+05:30"))
        self.store.record_news_completion("news-1000", self.at("2026-12-23T10:10:00+05:30"))
        delayed = self.intro("2026-12-23T10:10:01+05:30")
        self.assertIsNotNone(delayed)
        self.assertEqual(delayed.item_id, "2026-12-23T10:00:00+05:30")

    def test_half_hour_news_defers_its_intro_until_news_finishes(self):
        self.store.add_news(
            "Malayalam bulletin", "bulletin.mp3",
            "2026-12-23T10:30:00+05:30", 600, news_id="news-1030",
        )
        self.assertIsNone(self.intro("2026-12-23T10:35:00+05:30"))
        self.store.record_news_completion("news-1030", self.at("2026-12-23T10:40:00+05:30"))
        delayed = self.intro("2026-12-23T10:40:01+05:30")
        self.assertIsNotNone(delayed)
        self.assertEqual(delayed.item_id, "2026-12-23T10:30:00+05:30")
        self.store.record_intro_slot(delayed.item_id)
        next_intro = self.intro("2026-12-23T10:45:00+05:30")
        self.assertIsNotNone(next_intro)
        self.assertEqual(next_intro.item_id, "2026-12-23T10:45:00+05:30")

    def test_missed_slots_coalesce_to_latest_quarter_after_long_news(self):
        self.store.add_news(
            "Extended bulletin", "bulletin.mp3",
            "2026-12-23T11:00:00+05:30", 1200, news_id="news-1100",
        )
        self.assertIsNone(self.intro("2026-12-23T11:07:00+05:30"))
        self.store.record_news_completion("news-1100", self.at("2026-12-23T11:20:00+05:30"))
        delayed = self.intro("2026-12-23T11:20:01+05:30")
        self.assertIsNotNone(delayed)
        self.assertEqual(delayed.item_id, "2026-12-23T11:15:00+05:30")
        self.store.record_intro_slot(delayed.item_id)
        self.assertIsNone(self.intro("2026-12-23T11:21:00+05:30"))

    def test_completed_slot_is_not_repeated_after_restart(self):
        instant = self.at("2026-12-23T10:00:00+05:30")
        first = self.store.intro_decision(instant, "rf983-intro.mp3")
        self.assertIsNotNone(first)
        self.store.record_intro_slot(first.item_id)
        restarted = AutomationStore(self.root / "automation.sqlite3", self.media)
        self.assertIsNone(restarted.intro_decision(instant, "rf983-intro.mp3"))

    def test_intro_history_accepts_only_quarter_hour_boundaries(self):
        for minute in ("00", "15", "30", "45"):
            with self.subTest(valid_minute=minute):
                slot = f"2026-12-23T10:{minute}:00+05:30"
                self.store.record_intro_slot(slot)
        for minute in ("01", "10", "14", "16", "29", "31", "46"):
            with self.subTest(invalid_minute=minute):
                with self.assertRaises(AutomationError):
                    self.store.record_intro_slot(
                        f"2026-12-23T11:{minute}:00+05:30"
                    )

    def test_missing_intro_configuration_disables_intro(self):
        self.assertIsNone(
            self.store.intro_decision(self.at("2026-12-23T10:15:00+05:30"), None)
        )

    def test_intro_path_must_resolve_inside_media_root(self):
        with self.assertRaises(AutomationError):
            self.store.intro_decision(
                self.at("2026-12-23T10:15:00+05:30"), "../outside.mp3"
            )


if __name__ == "__main__":
    unittest.main()
