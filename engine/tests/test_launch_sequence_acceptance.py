"""Launch-night acceptance tests for the RF983 fixed-clock playout sequence.

These tests exercise scheduling decisions only. They do not start an encoder,
connect to Icecast, or play media.
"""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from automation import AutomationStore


IST = "+05:30"


class LaunchSequenceAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.media = self.root / "media"
        self.media.mkdir()
        for name in ("intro.mp3", "news.mp3", "song.mp3"):
            (self.media / name).write_bytes(b"fixture-audio")
        self.store = AutomationStore(self.root / "automation.sqlite3", self.media)
        self.track = self.store.add_track(
            "Multilingual rotation fixture", "RF983 Test", "ml", "test",
            "song.mp3", 180,
        )
        self.playlist = self.store.create_playlist("Launch fixture", [self.track.id])

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def at(hour: int, minute: int, second: int = 0) -> datetime:
        return datetime.fromisoformat(
            f"2026-12-26T{hour:02d}:{minute:02d}:{second:02d}{IST}"
        )

    def add_launch_news(self):
        for index in range(12):
            instant = self.at(18 + index // 2, 30 if index % 2 else 0)
            self.store.add_news(
                f"Malayalam bulletin {index + 1}", "news.mp3",
                instant.isoformat(), 600, language="ml",
                news_id=f"launch-news-{index + 1:02d}",
            )

    def choose(self, instant: datetime):
        return self.store.next_decision(
            self.playlist, instant, cooldown_tracks=0,
        )

    def test_news_then_coincident_intro_then_music_at_first_launch_slot(self):
        news_start = self.at(18, 0)
        self.store.add_news(
            "Malayalam 18:00 bulletin", "news.mp3",
            news_start.isoformat(), 600, news_id="news-1800",
        )
        self.assertEqual(self.choose(self.at(18, 5)).kind, "news")
        self.assertIsNone(self.store.intro_decision(self.at(18, 5), "intro.mp3"))

        after_news = self.at(18, 10, 1)
        self.store.record_news_completion("news-1800", after_news)
        self.assertEqual(self.choose(after_news).kind, "music")
        intro = self.store.intro_decision(after_news, "intro.mp3")
        self.assertIsNotNone(intro)
        self.assertEqual(intro.item_id, news_start.isoformat())
        self.store.record_intro_slot(intro.item_id, self.at(18, 11))

        next_intro = self.store.intro_decision(self.at(18, 15), "intro.mp3")
        self.assertIsNotNone(next_intro)
        self.assertEqual(next_intro.item_id, self.at(18, 15).isoformat())
        self.store.record_intro_slot(next_intro.item_id, self.at(18, 16))
        self.assertEqual(self.choose(self.at(18, 16, 1)).kind, "music")
        self.assertIsNone(self.store.intro_decision(self.at(18, 16, 1), "intro.mp3"))

    def test_news_at_half_hour_boundary_defers_its_intro_then_keeps_quarter_hour_slot(self):
        news_start = self.at(18, 30)
        self.store.add_news(
            "Malayalam 18:30 bulletin", "news.mp3",
            news_start.isoformat(), 600, news_id="news-1830",
        )
        self.assertEqual(self.choose(self.at(18, 35)).kind, "news")
        self.assertIsNone(self.store.intro_decision(self.at(18, 35), "intro.mp3"))
        after_news = self.at(18, 40, 1)
        self.store.record_news_completion("news-1830", after_news)
        intro = self.store.intro_decision(after_news, "intro.mp3")
        self.assertIsNotNone(intro)
        self.assertEqual(intro.item_id, news_start.isoformat())
        self.store.record_intro_slot(intro.item_id, self.at(18, 41))
        next_intro = self.store.intro_decision(self.at(18, 45), "intro.mp3")
        self.assertIsNotNone(next_intro)
        self.assertEqual(next_intro.item_id, self.at(18, 45).isoformat())

    def test_intervening_quarter_hour_slot_coalesces_to_latest_after_long_news(self):
        self.store.add_news(
            "Malayalam bulletin", "news.mp3",
            self.at(18, 0).isoformat(), 600, news_id="news-extended",
        )
        self.assertIsNone(self.store.intro_decision(self.at(18, 5), "intro.mp3"))
        self.store.record_news_completion("news-extended", self.at(18, 10, 1))
        # A delayed poll coalesces missed intro slots to the latest clock slot.
        delayed = self.store.intro_decision(self.at(18, 32, 1), "intro.mp3")
        self.assertIsNotNone(delayed)
        self.assertEqual(delayed.item_id, self.at(18, 30).isoformat())
        self.store.record_intro_slot(delayed.item_id, self.at(18, 33))
        self.assertIsNone(self.store.intro_decision(self.at(18, 32, 2), "intro.mp3"))

    def test_next_quarter_hour_intro_slot_after_ten_minute_news(self):
        self.store.add_news(
            "Extended Malayalam bulletin", "news.mp3",
            self.at(18, 0).isoformat(), 600, news_id="news-extended",
        )
        completed_at = self.at(18, 10)
        self.store.record_news_completion("news-extended", completed_at)
        self.assertEqual(
            [item for item in self.store.due_items(completed_at) if item.kind == "news"],
            [],
        )
        self.assertIsNotNone(self.store.intro_decision(self.at(18, 10, 1), "intro.mp3"))
        delayed = self.store.intro_decision(self.at(18, 10, 1), "intro.mp3")
        self.assertIsNotNone(delayed)
        self.assertEqual(delayed.item_id, self.at(18, 0).isoformat())

    def test_launch_night_six_hour_window_has_news_priority_and_twenty_four_intro_slots(self):
        self.add_launch_news()
        completed_intro_slots = []

        for half_hour_index in range(12):
            hour = 18 + half_hour_index // 2
            minute = 30 if half_hour_index % 2 else 0
            news_start = self.at(hour, minute)

            self.assertEqual(self.choose(news_start + timedelta(minutes=5)).kind, "news")
            self.assertIsNone(
                self.store.intro_decision(
                    news_start + timedelta(minutes=5), "intro.mp3"
                )
            )

            after_news = news_start + timedelta(minutes=10, seconds=1)
            self.store.record_news_completion(f"launch-news-{half_hour_index + 1:02d}", after_news)
            self.assertEqual(self.choose(after_news).kind, "music")
            coincident_intro = self.store.intro_decision(after_news, "intro.mp3")
            self.assertIsNotNone(coincident_intro)
            self.assertEqual(coincident_intro.item_id, news_start.isoformat())
            self.store.record_intro_slot(
                coincident_intro.item_id,
                after_news + timedelta(minutes=1),
            )
            completed_intro_slots.append(coincident_intro.item_id)

            intro_time = news_start + timedelta(minutes=15)
            intro = self.store.intro_decision(intro_time, "intro.mp3")
            self.assertIsNotNone(intro)
            self.assertEqual(intro.kind, "intro")
            self.assertEqual(intro.item_id, intro_time.isoformat())
            self.store.record_intro_slot(intro.item_id, intro_time)
            completed_intro_slots.append(intro.item_id)

            music_time = intro_time + timedelta(minutes=1)
            self.assertEqual(self.choose(music_time).kind, "music")
            self.assertIsNone(self.store.intro_decision(music_time, "intro.mp3"))

        self.assertEqual(len(completed_intro_slots), 24)
        self.assertEqual(len(set(completed_intro_slots)), 24)


    def test_full_day_simulation_keeps_48_news_slots_and_96_intro_slots_consistent(self):
        start_of_day = self.at(0, 0)
        news_ids = []
        for index in range(48):
            slot = start_of_day + timedelta(minutes=30 * index)
            news_id = f"full-day-news-{index + 1:02d}"
            self.store.add_news(
                f"Malayalam bulletin {index + 1}", "news.mp3",
                slot.isoformat(), 600, language="ml", news_id=news_id,
            )
            news_ids.append(news_id)

        completed_news = []
        completed_intros = []
        for index, news_id in enumerate(news_ids):
            slot = start_of_day + timedelta(minutes=30 * index)
            during_news = slot + timedelta(minutes=5)
            self.assertEqual(self.choose(during_news).kind, "news")
            self.assertIsNone(self.store.intro_decision(during_news, "intro.mp3"))

            bulletin_end = slot + timedelta(minutes=10)
            self.store.record_news_completion(news_id, bulletin_end)
            after_news = bulletin_end + timedelta(seconds=1)
            self.assertEqual(self.choose(after_news).kind, "music")

            coincident_intro = self.store.intro_decision(after_news, "intro.mp3")
            self.assertIsNotNone(coincident_intro)
            self.assertEqual(coincident_intro.item_id, slot.isoformat())
            self.store.record_intro_slot(coincident_intro.item_id, after_news)
            completed_intros.append(coincident_intro.item_id)

            quarter_hour = slot + timedelta(minutes=15)
            next_intro = self.store.intro_decision(quarter_hour, "intro.mp3")
            self.assertIsNotNone(next_intro)
            self.assertEqual(next_intro.item_id, quarter_hour.isoformat())
            self.store.record_intro_slot(next_intro.item_id, quarter_hour)
            completed_intros.append(next_intro.item_id)

            music_resume = quarter_hour + timedelta(minutes=1)
            self.assertEqual(self.choose(music_resume).kind, "music")
            self.assertIsNone(self.store.intro_decision(music_resume, "intro.mp3"))
            completed_news.append(news_id)

        self.assertEqual(len(completed_news), 48)
        self.assertEqual(len(set(completed_news)), 48)
        self.assertEqual(len(completed_intros), 96)
        self.assertEqual(len(set(completed_intros)), 96)

    def test_completed_slot_survives_store_restart(self):
        instant = self.at(18, 0)
        first = self.store.intro_decision(instant, "intro.mp3")
        self.assertIsNotNone(first)
        self.store.record_intro_slot(first.item_id, instant)

        restarted = AutomationStore(self.root / "automation.sqlite3", self.media)
        self.assertIsNone(restarted.intro_decision(instant, "intro.mp3"))

    def test_missing_intro_asset_configuration_keeps_intro_disabled(self):
        self.assertIsNone(self.store.intro_decision(self.at(18, 15), None))


if __name__ == "__main__":
    unittest.main()
