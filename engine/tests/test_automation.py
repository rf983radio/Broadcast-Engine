import random
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from automation import AutomationError, AutomationStore, parse_time


class AutomationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.media = root / "media"
        self.media.mkdir()
        for name in ("a.mp3", "b.mp3", "album.mp3", "news.mp3", "fallback.mp3", "intro.mp3"):
            (self.media / name).write_bytes(b"fake-audio-fixture")
        self.store = AutomationStore(root / "state.sqlite3", self.media)
        self.a = self.store.add_track("Song A", "Artist A", "en", "pop", "a.mp3", 180)
        self.b = self.store.add_track("Song B", "Artist B", "hi", "film", "b.mp3", 210)
        self.playlist = self.store.create_playlist("Mixed languages", [self.a.id, self.b.id])

    def tearDown(self):
        self.tmp.cleanup()

    def test_album_metadata_round_trips_through_catalogue(self):
        track = self.store.add_track(
            "Album Track", "Album Artist", "ml", "film", "album.mp3", 180,
            album="Launch Collection",
        )
        listed = {item.id: item for item in self.store.list_tracks()}[track.id]
        self.assertEqual(track.album, "Launch Collection")
        self.assertEqual(listed.album, "Launch Collection")

    def test_legacy_catalogue_migrates_album_column_without_losing_tracks(self):
        import sqlite3
        legacy_db = Path(self.tmp.name) / "legacy.sqlite3"
        with sqlite3.connect(legacy_db) as db:
            db.execute("""CREATE TABLE tracks(
                id TEXT PRIMARY KEY, title TEXT NOT NULL, artist TEXT NOT NULL,
                language TEXT NOT NULL, category TEXT NOT NULL, path TEXT NOT NULL UNIQUE,
                duration_seconds INTEGER NOT NULL CHECK(duration_seconds > 0),
                enabled INTEGER NOT NULL DEFAULT 1, added_at TEXT NOT NULL
            )""")
            db.execute(
                "INSERT INTO tracks VALUES(?,?,?,?,?,?,?,?,?)",
                ("legacy-1", "Legacy Song", "Legacy Artist", "ml", "film",
                 "a.mp3", 180, 1, "2026-12-01T00:00:00+00:00"),
            )
        migrated = AutomationStore(legacy_db, self.media)
        (self.media / "legacy-new.mp3").write_bytes(b"new-legacy-audio-fixture")
        existing = migrated.list_tracks()[0]
        self.assertEqual(existing.id, "legacy-1")
        self.assertEqual(existing.album, "")
        added = migrated.add_track(
            "New Album Song", "New Artist", "ta", "film", "legacy-new.mp3", 190,
            album="New Album",
        )
        self.assertEqual(added.album, "New Album")
        self.assertEqual(len(migrated.list_tracks()), 2)

    def test_large_playlist_exceeds_sqlite_parameter_limit(self):
        ids = []
        with self.store._connect() as db:
            for index in range(1200):
                track_id = "bulk-" + str(index)
                ids.append(track_id)
                db.execute(
                    """INSERT INTO tracks
                    (id,title,artist,language,category,path,duration_seconds,enabled,added_at,album)
                    VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (track_id, "Bulk " + str(index), "Various", "ml", "library",
                     "bulk-" + str(index) + ".mp3", 180, 1,
                     "2026-12-01T00:00:00+00:00", ""),
                )
        playlist_id = self.store.create_playlist("Large catalogue playlist", ids)
        self.assertEqual(len(self.store.playlist_tracks(playlist_id)), 1200)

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

    def test_default_language_rotation_prioritises_malayalam_then_balances_history(self):
        (self.media / "ml.mp3").write_bytes(b"malayalam-fixture")
        malayalam = self.store.add_track("Malayalam Song", "Artist ML", "ml", "film", "ml.mp3", 180)
        playlist = self.store.create_playlist("Language mix", [self.a.id, self.b.id, malayalam.id])
        first = self.store.choose_track(playlist, cooldown_tracks=0, cooldown_artists=0, rng=random.Random(2))
        self.assertEqual(first.id, malayalam.id)
        self.store.record_play(malayalam.id)
        second = self.store.choose_track(playlist, cooldown_tracks=0, cooldown_artists=0, rng=random.Random(2))
        self.assertIn(second.language, {"en", "hi"})

    def test_language_rotation_accepts_full_language_names_and_custom_weights(self):
        (self.media / "ml.mp3").write_bytes(b"malayalam-fixture")
        malayalam = self.store.add_track("Malayalam Song", "Artist ML", "Malayalam", "film", "ml.mp3", 180)
        playlist = self.store.create_playlist("Custom language mix", [self.a.id, self.b.id, malayalam.id])
        chosen = self.store.choose_track(
            playlist, cooldown_tracks=0, cooldown_artists=0,
            language_weights={"English": 100, "Malayalam": 0, "Hindi": 0},
            rng=random.Random(3),
        )
        self.assertEqual(chosen.id, self.a.id)

    def test_language_rotation_rejects_invalid_weights(self):
        with self.assertRaisesRegex(AutomationError, "positive"):
            self.store.choose_track(self.playlist, language_weights={"ml": 0, "ta": 0})
        with self.assertRaisesRegex(AutomationError, "positive numbers"):
            self.store.choose_track(self.playlist, language_weights={"ml": True})

    def test_language_rotation_history_survives_store_restart(self):
        (self.media / "ml.mp3").write_bytes(b"malayalam-fixture")
        malayalam = self.store.add_track("Malayalam Song", "Artist ML", "ml", "film", "ml.mp3", 180)
        playlist = self.store.create_playlist("Restart language mix", [self.a.id, self.b.id, malayalam.id])
        self.store.record_play(malayalam.id)
        restarted = AutomationStore(self.store.database, self.media)
        chosen = restarted.choose_track(playlist, cooldown_tracks=0, cooldown_artists=0, rng=random.Random(2))
        self.assertIn(chosen.language, {"en", "hi"})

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
            self.store.add_news("English news", "news.mp3", "2026-12-20T10:00:00+00:00", 600, "en")
        news_id = self.store.add_news("വാർത്ത", "news.mp3", "2026-12-20T10:00:00+00:00", 600)
        due = self.store.due_items(datetime(2026, 12, 20, 10, 2, tzinfo=timezone.utc))
        self.assertEqual(due[0].id, news_id)
        self.assertEqual(due[0].language, "ml")

    def test_news_requires_ten_minutes_and_half_hour_ist_slot(self):
        with self.assertRaisesRegex(AutomationError, "exactly 600 seconds"):
            self.store.add_news("Too short", "news.mp3", "2026-12-20T10:00:00+00:00", 300)
        with self.assertRaisesRegex(AutomationError, "at :00 or :30"):
            self.store.add_news("Off slot", "news.mp3", "2026-12-20T10:15:00+05:30", 600)

    def test_only_one_bulletin_can_occupy_each_half_hour_slot(self):
        self.store.add_news("First", "news.mp3", "2026-12-20T10:00:00+00:00", 600)
        with self.assertRaisesRegex(AutomationError, "already scheduled"):
            self.store.add_news("Duplicate", "news.mp3", "2026-12-20T15:30:00+05:30", 600)

    def test_legacy_non_compliant_news_is_not_selected(self):
        with self.store._connect() as db:
            db.execute("INSERT INTO news(id,title,media_path,language,start_at,duration_seconds,enabled) VALUES(?,?,?,?,?,?,1)",
                       ("legacy", "Legacy", "news.mp3", "ml", "2026-12-20T10:15:00+05:30", 900))
        due = self.store.due_items(datetime(2026, 12, 20, 10, 20, tzinfo=timezone(timedelta(hours=5, minutes=30))))
        self.assertNotIn("legacy", {item.id for item in due})

    def test_suppressed_ineligible_news_allows_music_to_continue(self):
        news_id = self.store.add_news("Pending review", "news.mp3", "2026-12-20T10:00:00+00:00", 600)
        decision = self.store.next_decision(
            self.playlist, datetime(2026, 12, 20, 10, 2, tzinfo=timezone.utc),
            exclude_news_ids={news_id}, cooldown_tracks=0,
        )
        self.assertEqual(decision.kind, "music")

    def test_news_wins_over_programme(self):
        self.store.add_programme("Morning", "2026-12-20T09:00:00+00:00",
                                 "2026-12-20T11:00:00+00:00", "Asia/Kolkata", self.playlist)
        self.store.add_news("Bulletin", "news.mp3", "2026-12-20T10:00:00+00:00", 600)
        decision = self.store.next_decision(self.playlist,
                    datetime(2026, 12, 20, 10, 2, tzinfo=timezone.utc))
        self.assertEqual(decision.kind, "news")

    def test_overdue_news_remains_pending_in_slot_order_until_completed(self):
        first = self.store.add_news(
            "Morning bulletin", "news.mp3", "2026-12-20T09:00:00+05:30", 600
        )
        second = self.store.add_news(
            "Next bulletin", "news.mp3", "2026-12-20T09:30:00+05:30", 600
        )
        before_first = self.store.due_items(
            datetime(2026, 12, 20, 2, 59, 59, tzinfo=timezone.utc)
        )
        after_second_window = self.store.due_items(
            datetime(2026, 12, 20, 4, 10, tzinfo=timezone.utc)
        )
        self.assertNotIn(first, {item.id for item in before_first})
        self.assertEqual(
            [item.id for item in after_second_window if item.kind == "news"],
            [first, second],
        )
        decision = self.store.next_decision(
            self.playlist, datetime(2026, 12, 20, 4, 10, tzinfo=timezone.utc),
            cooldown_tracks=0,
        )
        self.assertEqual(decision.kind, "news")
        self.assertEqual(decision.item_id, first)

        self.store.record_news_completion(
            first, datetime(2026, 12, 20, 4, 11, tzinfo=timezone.utc)
        )
        remaining = self.store.due_items(
            datetime(2026, 12, 20, 4, 12, tzinfo=timezone.utc)
        )
        self.assertEqual(
            [item.id for item in remaining if item.kind == "news"], [second]
        )
        self.store.record_news_completion(
            second, datetime(2026, 12, 20, 4, 13, tzinfo=timezone.utc)
        )
        completed = self.store.due_items(
            datetime(2026, 12, 20, 4, 14, tzinfo=timezone.utc)
        )
        self.assertEqual([item for item in completed if item.kind == "news"], [])

    def test_intro_uses_quarter_hour_ist_slots_once_completed(self):
        from zoneinfo import ZoneInfo
        at_0902 = datetime(2026, 12, 20, 9, 2, tzinfo=ZoneInfo("Asia/Kolkata"))
        decision = self.store.intro_decision(at_0902, "a.mp3")
        self.assertEqual(decision.kind, "intro")
        self.assertEqual(decision.item_id, "2026-12-20T09:00:00+05:30")
        self.store.record_intro_slot(decision.item_id, completed_at=at_0902)
        at_091459 = datetime(2026, 12, 20, 9, 14, 59, tzinfo=ZoneInfo("Asia/Kolkata"))
        self.assertIsNone(self.store.intro_decision(at_091459, "a.mp3"))
        at_0915 = datetime(2026, 12, 20, 9, 15, tzinfo=ZoneInfo("Asia/Kolkata"))
        next_slot = self.store.intro_decision(at_0915, "a.mp3")
        self.assertEqual(next_slot.item_id, "2026-12-20T09:15:00+05:30")

    def test_news_owns_same_quarter_hour_intro_slot_until_bulletin_ends(self):
        from zoneinfo import ZoneInfo
        self.store.record_intro_slot(
            "2026-12-20T09:15:00+05:30",
            completed_at=datetime(2026, 12, 20, 9, 16, tzinfo=ZoneInfo("Asia/Kolkata")),
        )
        news_id = self.store.add_news(
            "Half-hour bulletin", "news.mp3", "2026-12-20T09:30:00+05:30", 600
        )
        at_news_start = datetime(2026, 12, 20, 9, 30, tzinfo=ZoneInfo("Asia/Kolkata"))
        self.assertIsNone(self.store.intro_decision(at_news_start, "a.mp3"))
        during_news = datetime(2026, 12, 20, 9, 39, 59, tzinfo=ZoneInfo("Asia/Kolkata"))
        self.assertIsNone(self.store.intro_decision(during_news, "a.mp3"))
        after_news = datetime(2026, 12, 20, 9, 40, tzinfo=ZoneInfo("Asia/Kolkata"))
        self.store.record_news_completion(news_id, after_news)
        self.assertEqual([item for item in self.store.due_items(after_news) if item.kind == "news"], [])
        delayed_intro = self.store.intro_decision(after_news, "a.mp3")
        self.assertEqual(delayed_intro.item_id, "2026-12-20T09:30:00+05:30")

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
        self.store.add_news("Bulletin", "news.mp3", "2026-12-20T10:00:00+00:00", 600)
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


    def test_due_news_remains_pending_after_nominal_bulletin_window_until_completed(self):
        news_id = self.store.add_news(
            "Bulletin", "news.mp3", "2026-12-20T10:00:00+00:00", 600
        )
        late = self.store.due_items(datetime(2026, 12, 20, 10, 15, tzinfo=timezone.utc))
        self.assertIn(news_id, {item.id for item in late})
        self.store.record_news_completion(
            news_id, datetime(2026, 12, 20, 10, 25, tzinfo=timezone.utc)
        )
        after = self.store.due_items(datetime(2026, 12, 20, 10, 26, tzinfo=timezone.utc))
        self.assertNotIn(news_id, {item.id for item in after})

    def test_overdue_news_slots_remain_ordered_until_each_is_completed(self):
        first_id = self.store.add_news(
            "Morning bulletin", "news.mp3", "2026-12-20T10:00:00+00:00", 600
        )
        second_id = self.store.add_news(
            "Next bulletin", "news.mp3", "2026-12-20T10:30:00+00:00", 600
        )
        delayed = self.store.due_items(
            datetime(2026, 12, 20, 10, 45, tzinfo=timezone.utc)
        )
        news_ids = [item.id for item in delayed if item.kind == "news"]
        self.assertEqual(news_ids, [first_id, second_id])
        self.store.record_news_completion(
            first_id, datetime(2026, 12, 20, 10, 46, tzinfo=timezone.utc)
        )
        remaining = self.store.due_items(
            datetime(2026, 12, 20, 10, 47, tzinfo=timezone.utc)
        )
        self.assertEqual(
            [item.id for item in remaining if item.kind == "news"],
            [second_id],
        )

    def test_news_failure_uses_bounded_retry_then_terminal_failure(self):
        news_id = self.store.add_news(
            "Bulletin", "news.mp3", "2026-12-20T10:00:00+00:00", 600
        )
        failed_at = datetime(2026, 12, 20, 10, 15, tzinfo=timezone.utc)
        first = self.store.record_news_failure(news_id, "decoder_failed", failed_at)
        self.assertEqual(first["status"], "retry")
        before_retry = self.store.due_items(datetime(2026, 12, 20, 10, 15, 30, tzinfo=timezone.utc))
        self.assertNotIn(news_id, {item.id for item in before_retry})
        at_retry = self.store.due_items(datetime(2026, 12, 20, 10, 16, tzinfo=timezone.utc))
        self.assertIn(news_id, {item.id for item in at_retry})
        second = self.store.record_news_failure(
            news_id, "decoder_failed", datetime(2026, 12, 20, 10, 16, tzinfo=timezone.utc)
        )
        third = self.store.record_news_failure(
            news_id, "decoder_failed", datetime(2026, 12, 20, 10, 18, tzinfo=timezone.utc)
        )
        self.assertEqual(second["status"], "retry")
        self.assertEqual(third["status"], "failed")
        terminal = self.store.due_items(datetime(2026, 12, 20, 10, 20, tzinfo=timezone.utc))
        self.assertNotIn(news_id, {item.id for item in terminal})

    def test_overdue_news_survives_store_restart_until_completion(self):
        news_id = self.store.add_news(
            "Restart bulletin", "news.mp3", "2026-12-20T10:00:00+00:00", 600
        )
        before_restart = self.store.due_items(
            datetime(2026, 12, 20, 10, 45, tzinfo=timezone.utc)
        )
        self.assertIn(news_id, {item.id for item in before_restart})
        restarted = AutomationStore(self.store.database, self.media)
        after_restart = restarted.due_items(
            datetime(2026, 12, 20, 10, 46, tzinfo=timezone.utc)
        )
        self.assertIn(news_id, {item.id for item in after_restart})
        restarted.record_news_completion(
            news_id, datetime(2026, 12, 20, 10, 47, tzinfo=timezone.utc)
        )
        after_completion = restarted.due_items(
            datetime(2026, 12, 20, 10, 48, tzinfo=timezone.utc)
        )
        self.assertNotIn(news_id, {item.id for item in after_completion})

    def test_news_retry_deadline_and_attempt_count_survive_store_restart(self):
        news_id = self.store.add_news(
            "Retry bulletin", "news.mp3", "2026-12-20T10:00:00+00:00", 600
        )
        failed_at = datetime(2026, 12, 20, 10, 15, tzinfo=timezone.utc)
        first = self.store.record_news_failure(news_id, "decoder_failed", failed_at)
        self.assertEqual(first["attempts"], 1)
        restarted = AutomationStore(self.store.database, self.media)
        before_retry = restarted.due_items(
            datetime(2026, 12, 20, 10, 15, 59, tzinfo=timezone.utc)
        )
        self.assertNotIn(news_id, {item.id for item in before_retry})
        at_retry = restarted.due_items(
            datetime(2026, 12, 20, 10, 16, tzinfo=timezone.utc)
        )
        self.assertIn(news_id, {item.id for item in at_retry})
        second = restarted.record_news_failure(
            news_id, "decoder_failed", datetime(2026, 12, 20, 10, 16, tzinfo=timezone.utc)
        )
        self.assertEqual(second["attempts"], 2)
        restarted_again = AutomationStore(self.store.database, self.media)
        third = restarted_again.record_news_failure(
            news_id, "decoder_failed", datetime(2026, 12, 20, 10, 18, tzinfo=timezone.utc)
        )
        self.assertEqual(third["status"], "failed")
        terminal = restarted_again.due_items(
            datetime(2026, 12, 20, 10, 20, tzinfo=timezone.utc)
        )
        self.assertNotIn(news_id, {item.id for item in terminal})
    def test_news_completion_is_idempotent_and_overrides_retry(self):
        news_id = self.store.add_news(
            "Bulletin", "news.mp3", "2026-12-20T10:00:00+00:00", 600
        )
        self.store.record_news_failure(
            news_id, "temporary", datetime(2026, 12, 20, 10, 10, tzinfo=timezone.utc)
        )
        self.store.record_news_completion(
            news_id, datetime(2026, 12, 20, 10, 12, tzinfo=timezone.utc)
        )
        self.store.record_news_completion(
            news_id, datetime(2026, 12, 20, 10, 13, tzinfo=timezone.utc)
        )
        due = self.store.due_items(datetime(2026, 12, 20, 10, 20, tzinfo=timezone.utc))
        self.assertNotIn(news_id, {item.id for item in due})


    def test_intro_due_during_news_plays_immediately_after_bulletin(self):
        news_id = self.store.add_news(
            "Bulletin", "news.mp3", "2026-12-20T10:00:00+05:30", 600
        )
        during_news = datetime.fromisoformat("2026-12-20T10:05:00+05:30")
        self.assertIsNone(self.store.intro_decision(during_news, "intro.mp3"))
        self.store.record_news_completion(
            news_id, datetime.fromisoformat("2026-12-20T10:09:59+05:30")
        )
        after_news = datetime.fromisoformat("2026-12-20T10:10:00+05:30")
        intro = self.store.intro_decision(after_news, "intro.mp3")
        self.assertIsNotNone(intro)
        self.assertEqual(intro.kind, "intro")
        self.assertEqual(intro.item_id, "2026-12-20T10:00:00+05:30")

    def test_intro_slots_coalesce_to_latest_quarter_hour_after_long_news(self):
        news_id = self.store.add_news(
            "Bulletin", "news.mp3", "2026-12-20T10:00:00+05:30", 600
        )
        self.store.record_news_completion(
            news_id, datetime.fromisoformat("2026-12-20T10:19:00+05:30")
        )
        intro = self.store.intro_decision(
            datetime.fromisoformat("2026-12-20T10:20:00+05:30"), "intro.mp3"
        )
        self.assertIsNotNone(intro)
        self.assertEqual(intro.item_id, "2026-12-20T10:15:00+05:30")

    def test_intro_does_not_get_held_by_news_rejected_by_content_governance(self):
        news_id = self.store.add_news(
            "Pending review", "news.mp3", "2026-12-20T10:00:00+05:30", 600
        )
        at = datetime.fromisoformat("2026-12-20T10:05:00+05:30")
        self.assertIsNone(self.store.intro_decision(at, "intro.mp3"))
        intro = self.store.intro_decision(
            at, "intro.mp3", exclude_news_ids={news_id}
        )
        self.assertIsNotNone(intro)
        self.assertEqual(intro.item_id, "2026-12-20T10:00:00+05:30")

    def test_intro_clock_rollback_does_not_replay_a_completed_slot(self):
        from zoneinfo import ZoneInfo
        zone = ZoneInfo("Asia/Kolkata")
        completed = datetime(2026, 12, 20, 10, 15, tzinfo=zone)
        self.store.record_intro_slot(
            "2026-12-20T10:15:00+05:30", completed_at=completed
        )
        rolled_back = datetime(2026, 12, 20, 10, 5, tzinfo=zone)
        self.assertIsNone(self.store.intro_decision(rolled_back, "intro.mp3"))
        moved_forward = datetime(2026, 12, 20, 10, 30, tzinfo=zone)
        next_slot = self.store.intro_decision(moved_forward, "intro.mp3")
        self.assertEqual(next_slot.item_id, "2026-12-20T10:30:00+05:30")

    def test_intro_completion_history_survives_store_restart(self):
        from zoneinfo import ZoneInfo
        slot = "2026-12-20T10:15:00+05:30"
        self.store.record_intro_slot(
            slot, completed_at=datetime(2026, 12, 20, 10, 15, tzinfo=ZoneInfo("Asia/Kolkata"))
        )
        restarted = AutomationStore(self.store.database, self.media)
        at = datetime(2026, 12, 20, 10, 20, tzinfo=ZoneInfo("Asia/Kolkata"))
        self.assertIsNone(restarted.intro_decision(at, "intro.mp3"))


    def test_concurrent_news_failures_do_not_lose_attempts(self):
        from concurrent.futures import ThreadPoolExecutor

        news_id = self.store.add_news(
            "Bulletin", "news.mp3", "2026-12-20T10:00:00+00:00", 600
        )
        failed_at = datetime(2026, 12, 20, 10, 15, tzinfo=timezone.utc)
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(
                lambda _: self.store.record_news_failure(
                    news_id, "decoder_failed", failed_at, max_attempts=100
                ),
                range(16),
            ))
        self.assertEqual(max(result["attempts"] for result in results), 16)
        with self.store._connect() as db:
            state = db.execute(
                "SELECT attempts,status FROM news_play_state WHERE news_id=?",
                (news_id,),
            ).fetchone()
        self.assertEqual(state["attempts"], 16)
        self.assertEqual(state["status"], "retry")

    def test_completion_wins_over_failure_after_concurrent_state_transition(self):
        news_id = self.store.add_news(
            "Bulletin", "news.mp3", "2026-12-20T10:00:00+00:00", 600
        )
        self.store.record_news_completion(
            news_id, datetime(2026, 12, 20, 10, 10, tzinfo=timezone.utc)
        )
        result = self.store.record_news_failure(
            news_id, "late_decoder_callback",
            datetime(2026, 12, 20, 10, 11, tzinfo=timezone.utc),
        )
        self.assertEqual(result["status"], "completed")
        due = self.store.due_items(
            datetime(2026, 12, 20, 10, 20, tzinfo=timezone.utc)
        )
        self.assertNotIn(news_id, {item.id for item in due})

    def test_parse_time_requires_offset(self):
        with self.assertRaises(AutomationError):
            parse_time("2026-12-20T10:00:00")



    def test_news_retry_deadline_compares_equivalent_timezone_offsets(self):
        news_id = self.store.add_news(
            "Bulletin", "news.mp3", "2026-12-20T10:00:00+00:00", 600
        )
        self.store.record_news_failure(
            news_id, "temporary", datetime(2026, 12, 20, 10, 15, tzinfo=timezone.utc)
        )
        # 15:45:59 IST is one second before 10:16 UTC; 15:46 IST
        # is the same instant as the retry deadline.
        before_retry_ist = datetime.fromisoformat("2026-12-20T15:45:59+05:30")
        at_retry_ist = datetime.fromisoformat("2026-12-20T15:46:00+05:30")
        before = self.store.due_items(before_retry_ist)
        at = self.store.due_items(at_retry_ist)
        self.assertNotIn(news_id, {item.id for item in before})
        self.assertIn(news_id, {item.id for item in at})


    def test_due_news_remains_pending_after_multiple_days_until_completed(self):
        news_id = self.store.add_news(
            "Bulletin", "news.mp3", "2026-12-20T10:00:00+00:00", 600
        )
        long_overdue = self.store.due_items(
            datetime(2026, 12, 22, 10, 15, tzinfo=timezone.utc)
        )
        self.assertIn(news_id, {item.id for item in long_overdue})

if __name__ == "__main__":
    unittest.main()
