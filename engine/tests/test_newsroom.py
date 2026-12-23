import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from newsroom import (
    NewsroomError, choose_news_boundary_action, estimate_script_duration_seconds,
    find_similar_stories, parse_ffprobe_report, validate_bulletin_slot,
    validate_malayalam_script, validate_source_evidence,
)


class NewsroomTests(unittest.TestCase):
    def test_source_evidence_requires_exact_registered_domain_and_timestamps(self):
        valid = validate_source_evidence(
            "https://news.example.org/releases/item-1/",
            "news.example.org", "2026-12-23T09:00:00+05:30",
            "2026-12-23T09:05:00+05:30", "a" * 64,
        )
        self.assertEqual(valid["source_url"], "https://news.example.org/releases/item-1?a="[:0] + "https://news.example.org/releases/item-1?")
        with self.assertRaises(NewsroomError):
            validate_source_evidence("https://evil.example.net/story", "news.example.org",
                "2026-12-23T09:00:00+05:30", "2026-12-23T09:05:00+05:30", "a" * 64)

    def test_source_publication_cannot_be_after_retrieval(self):
        with self.assertRaises(NewsroomError):
            validate_source_evidence("https://news.example.org/a", "news.example.org",
                "2026-12-23T10:00:00+05:30", "2026-12-23T09:00:00+05:30", "a" * 64)

    def test_malayalam_script_rejects_latin_words(self):
        validate_malayalam_script("കേരളത്തിലെ ഇന്നത്തെ പ്രധാന വാർത്തകൾ")
        with self.assertRaises(NewsroomError):
            validate_malayalam_script("Kerala വാർത്ത")

    def test_script_duration_is_estimate_only(self):
        self.assertEqual(estimate_script_duration_seconds("ഇന്ന് വാർത്തകൾ കേരളത്തിൽ", 120), 2)

    def test_similar_headlines_are_flagged_not_merged(self):
        matches = find_similar_stories("കേരളത്തിലെ പ്രധാന വാർത്ത ഇന്ന്",
            [{"story_id": "old-1", "headline": "കേരളത്തിലെ പ്രധാന വാർത്ത ഇന്നത്തെ"}])
        self.assertEqual(matches[0].story_id, "old-1")
        self.assertGreater(matches[0].score, 0.5)

    def test_bulletin_must_be_exactly_ten_minutes_on_half_hour_boundary(self):
        start = "2026-12-23T10:30:00+05:30"
        end = "2026-12-23T10:40:00+05:30"
        validate_bulletin_slot(start, end)
        with self.assertRaises(NewsroomError):
            validate_bulletin_slot("2026-12-23T10:31:00+05:30", end)
        with self.assertRaises(NewsroomError):
            validate_bulletin_slot(start, "2026-12-23T10:41:00+05:30")

    def test_ffprobe_report_requires_ten_minute_audio_and_audio_stream(self):
        payload = json.dumps({
            "format": {"duration": "600.0"},
            "streams": [{"codec_type": "audio", "codec_name": "mp3",
                         "sample_rate": "44100", "channels": 2}],
        })
        report = parse_ffprobe_report(payload)
        self.assertEqual(report.duration_seconds, 600.0)
        self.assertEqual(report.sample_rate, 44100)
        with self.assertRaises(NewsroomError):
            parse_ffprobe_report(payload.replace("600.0", "540.0"))
        with self.assertRaises(NewsroomError):
            parse_ffprobe_report(json.dumps({"format": {"duration": "600"}, "streams": []}))

    def test_news_waits_for_song_boundary_but_beats_intro(self):
        self.assertEqual(choose_news_boundary_action(True, True, "music"), "finish_current_song")
        self.assertEqual(choose_news_boundary_action(True, True, "intro"), "play_news")
        self.assertEqual(choose_news_boundary_action(True, True, "music", True), "play_news")

    def test_unapproved_news_does_not_displace_music_or_intro(self):
        self.assertEqual(choose_news_boundary_action(True, False, "music"), "continue_current")
        self.assertEqual(choose_news_boundary_action(True, False, None), "music")


if __name__ == "__main__":
    unittest.main()
