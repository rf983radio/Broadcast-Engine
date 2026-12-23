import random
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from automation import AutomationError, AutomationStore, parse_time


class AutomationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.media = root / "media"
        self.media.mkdir()
        for name in ("a.mp3", "b.mp3", "news.mp3", "fallback.mp3"):
            (self.media / name).write_bytes(b"fake-audio-fixture")
        self.store = AutomationStore(root / "state.sqlite3", self.media)
        self.a = self.store.add_track("Song A", "Artist A", "en", "pop", "a.mp3", 180)
        self.b = self.store.add_track("Song B", "Artist B", "hi", "film", "b.mp3", 210)
        self.playlist = self.store.create_playlist("Mixed languages", [self.a.id, self.b.id])

    def tearDown(self):
        self.tmp.cleanup()

    def test_catalog_and_playlist_order(self):
        self.assertEqual([x.id for x in self.store.playlist_tracks(self.playlist)], [self.a.id, self.b.id])

    def test_reject_path_traversal(self):
        with self.assertRaises(AutomationError):
            self.store.add_track("Escape", "Artist", "en", "pop", "../outside.mp3", 120)

    def test_reject_missing_and_unsupported_media(self):
        with self.assertRaises(AutomationError):
            self.store.add_track("Missing", "Artist", "en", "pop", "absent.mp3", 120)
        (self.media / "bad.txt").write_text("x")
        with self.assertRaises(AutomationError):
            self.store.add_track("Bad", "Artist", "en", "pop", "bad.txt", 120)

    def test_reject_duplicate_playlist_tracks(self):
        with self.assertRaises(AutomationError):
            self.store.create_playlist("Duplicate", [self.a.id, self.a.id])

    def test_reject_unknown_track(self):
        with self.assertRaises(AutomationError):
            self.store.create_playlist("Unknown", ["not-a-track"])

    def test_rotation_avoids_recent_track(self):
        self.store.record_play(self.a.id)
        chosen = self.store.choose_track(self.playlist, cooldown_tracks=1, rng=random.Random(4))
        self.assertEqual(chosen.id, self.b.id)

    def test_artist_cooldown_avoids_recent_artist_when_alternative_exists(self):
        (self.media / "c.mp3").write_bytes(b"third-audio-fixture")
        same_artist = self.store.add_track(
            "Song C", "artist a", "ml", "film", "c.mp3", 190
        )
        playlist = self.store.create_playlist(
            "Artist diversity", [self.a.id, self.b.id, same_artist.id]
        )
        self.store.record_play(self.a.id)
        chosen = self.store.choose_track(
            playlist, cooldown_tracks=1, cooldown_artists=1,
            rng=random.Random(4),
        )
        self.assertEqual(chosen.id, self.b.id)

    def test_artist_cooldown_relaxes_when_only_recent_artist_remains(self):
        (self.media / "c.mp3").write_bytes(b"third-audio-fixture")
        same_artist = self.store.add_track(
            "Song C", "ARTIST A", "ml", "film", "c.mp3", 190
        )
        playlist = self.store.create_playlist(
            "Small artist pool", [self.a.id, same_artist.id]
        )
        self.store.record_play(self.a.id)
        chosen = self.store.choose_track(
            playlist, cooldown_tracks=1, cooldown_artists=1,
            rng=random.Random(4),
        )
        self.assertEqual(chosen.id, same_artist.id)

    def test_artist_cooldown_can_be_disabled(self):
        (self.media / "c.mp3").write_bytes(b"third-audio-fixture")
        same_artist = self.store.add_track(
            "Song C", "Artist A", "ml", "film", "c.mp3", 190
        )
        playlist = self.store.create_playlist(
            "No artist cooldown", [self.a.id, same_artist.id]
        )
        self.store.record_play(self.a.id)
        chosen = self.store.choose_track(
            playlist, cooldown_tracks=1, cooldown_artists=0,
            rng=random.Random(4),
        )
        self.assertEqual(chosen.id, same_artist.id)

    def test_empty_playlist_returns_none(self):
        empty = self.store.create_playlist("Empty", [])
        self.assertIsNone(self.store.choose_track(empty))

    def test_news_is_malayalam_only(self):
        with self.assertRaises(AutomationError):
            self.store.add_news("English news", "news.mp3", "2026-12-20T10:00:00+00:00", 300, "en")
        news_id = self.store.add_news("വാർത്ത", "news.mp3", "2026-12-20T10:00:00+00:00", 300)
        due = self.store.due_items(datetime(2026, 12, 20, 10, 2, tzinfo=timezone.utc))
        self.assertEqual(due[0].id, news_id)
        self.assertEqual(due[0].language, "ml")

    def test_news_wins_over_programme(self):
        self.store.add_programme("Morning", "2026-12-20T09:00:00+00:00",
                                 "2026-12-20T11:00:00+00:00", "Asia/Kolkata", self.playlist)
        self.store.add_news("Bulletin", "news.mp3", "2026-12-20T10:00:00+00:00", 300)
        decision = self.store.next_decision(self.playlist,
                    datetime(2026, 12, 20, 10, 2, tzinfo=timezone.utc))
        self.assertEqual(decision.kind, "news")

    def test_programme_selects_assigned_playlist(self):
        other = self.store.create_playlist("Other", [self.b.id])
        self.store.add_programme("Special", "2026-12-20T09:00:00+00:00",
                                 "2026-12-20T11:00:00+00:00", "Asia/Kolkata", other)
        decision = self.store.next_decision(self.playlist,
                    datetime(2026, 12, 20, 10, 2, tzinfo=timezone.utc),
                    cooldown_tracks=0)
        self.assertEqual(decision.item_id, self.b.id)
        self.assertEqual(decision.kind, "music")

    def test_recurring_programme_rejects_unknown_playlist(self):
        from recurring import RecurringScheduleStore
        with self.assertRaises(AutomationError):
            RecurringScheduleStore(self.store.database).create(
                "Broken weekly rule", 0, "08:00", "09:00", "Asia/Kolkata",
                "2026-12-01", None, "not-a-playlist"
            )

    def test_recurring_programme_selects_assigned_playlist(self):
        from recurring import RecurringScheduleStore
        other = self.store.create_playlist("Weekly show", [self.b.id])
        RecurringScheduleStore(self.store.database).create(
            "Weekly Malayalam Hour", 0, "08:00", "09:00", "Asia/Kolkata",
            "2026-12-01", "2027-01-31", other
        )
        decision = self.store.next_decision(
            self.playlist, datetime(2026, 12, 21, 3, 0, tzinfo=timezone.utc),
            cooldown_tracks=0
        )
        self.assertEqual(decision.item_id, self.b.id)
        self.assertEqual(decision.kind, "music")
        self.assertEqual(decision.reason, "scheduled playlist rotation")

    def test_fallback_for_empty_playlist(self):
        empty = self.store.create_playlist("No tracks", [])
        decision = self.store.next_decision(empty,
                    datetime(2026, 12, 20, 10, 2, tzinfo=timezone.utc),
                    fallback_path="fallback.mp3")
        self.assertEqual(decision.kind, "fallback")

    def test_failover_playlist_is_used_when_primary_is_empty(self):
        empty = self.store.create_playlist("Primary empty", [])
        failover = self.store.create_playlist("Continuity rotation", [self.a.id])
        decision = self.store.next_decision(
            empty, datetime(2026, 12, 20, 10, 2, tzinfo=timezone.utc),
            failover_playlist_id=failover, cooldown_tracks=0,
        )
        self.assertEqual(decision.kind, "music")
        self.assertEqual(decision.item_id, self.a.id)
        self.assertEqual(decision.reason, "failover playlist rotation")

    def test_primary_playlist_always_precedes_failover_playlist(self):
        failover = self.store.create_playlist("Continuity rotation", [self.a.id])
        decision = self.store.next_decision(
            self.playlist, datetime(2026, 12, 20, 10, 2, tzinfo=timezone.utc),
            failover_playlist_id=failover, cooldown_tracks=0,
        )
        self.assertEqual(decision.reason, "scheduled playlist rotation")
        self.assertIn(decision.item_id, {self.a.id, self.b.id})

    def test_scheduled_news_keeps_priority_over_failover_playlist(self):
        empty = self.store.create_playlist("Primary empty", [])
        failover = self.store.create_playlist("Continuity rotation", [self.a.id])
        self.store.add_news("Bulletin", "news.mp3", "2026-12-20T10:00:00+00:00", 300)
        decision = self.store.next_decision(
            empty, datetime(2026, 12, 20, 10, 2, tzinfo=timezone.utc),
            failover_playlist_id=failover, cooldown_tracks=0,
        )
        self.assertEqual(decision.kind, "news")
        self.assertEqual(decision.reason, "scheduled Malayalam news")

    def test_programme_playlist_remains_primary_before_failover(self):
        empty = self.store.create_playlist("Programme empty", [])
        failover = self.store.create_playlist("Continuity rotation", [self.a.id])
        programme_id = self.store.add_programme(
            "Special", "2026-12-20T09:00:00+00:00",
            "2026-12-20T11:00:00+00:00", "Asia/Kolkata", empty,
        )
        decision = self.store.next_decision(
            self.playlist, datetime(2026, 12, 20, 10, 2, tzinfo=timezone.utc),
            failover_playlist_id=failover, cooldown_tracks=0,
        )
        self.assertEqual(decision.item_id, self.a.id)
        self.assertEqual(decision.reason, "failover playlist rotation")
        self.assertEqual(decision.scheduled_item_id, programme_id)

    def test_schedule_requires_aware_times(self):
        with self.assertRaises(AutomationError):
            self.store.add_programme("Naive", "2026-12-20T09:00:00",
                                     "2026-12-20T10:00:00", "Asia/Kolkata")

    def test_programme_rejects_unknown_playlist(self):
        with self.assertRaisesRegex(AutomationError, "unknown playlist"):
            self.store.add_programme(
                "Broken", "2026-12-20T09:00:00+05:30",
                "2026-12-20T10:00:00+05:30", "Asia/Kolkata",
                playlist_id="missing-playlist",
            )

    def test_programme_rejects_non_text_description(self):
        with self.assertRaisesRegex(AutomationError, "description must be text"):
            self.store.add_programme(
                "Broken", "2026-12-20T09:00:00+05:30",
                "2026-12-20T10:00:00+05:30", "Asia/Kolkata",
                description=None,
            )

    def test_programme_is_due_at_start_but_not_at_end(self):
        programme_id = self.store.add_programme(
            "Morning", "2026-12-20T09:00:00+00:00",
            "2026-12-20T10:00:00+00:00", "UTC",
        )
        at_start = self.store.due_items(datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc))
        at_end = self.store.due_items(datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc))
        self.assertIn(programme_id, {item.id for item in at_start})
        self.assertNotIn(programme_id, {item.id for item in at_end})

    def test_parse_time_requires_offset(self):
        with self.assertRaises(AutomationError):
            parse_time("2026-12-20T10:00:00")


if __name__ == "__main__":
    unittest.main()
