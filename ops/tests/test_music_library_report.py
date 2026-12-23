import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from music_library_report import validate_track_metadata


class MusicLibraryMetadataTests(unittest.TestCase):
    def track(self, **updates):
        value = {
            "id": "track-1",
            "title": "Test title",
            "artist": "Test artist",
            "language": "ml",
            "category": "film",
            "path": "music/ml/film/test.mp3",
            "duration_seconds": 180,
        }
        value.update(updates)
        return value

    def test_valid_malayalam_track_metadata(self):
        self.assertEqual(validate_track_metadata(self.track()), [])

    def test_all_supported_languages_are_accepted(self):
        for language in ("ml", "ta", "hi", "en", "te"):
            with self.subTest(language=language):
                path = f"music/{language}/film/test.mp3"
                self.assertEqual(validate_track_metadata(
                    self.track(language=language, path=path)), [])

    def test_unknown_language_is_rejected(self):
        findings = validate_track_metadata(self.track(language="kn"))
        self.assertIn("unsupported_language", {item["code"] for item in findings})

    def test_language_directory_must_match_metadata(self):
        findings = validate_track_metadata(self.track(language="ta"))
        self.assertIn("language_path_conflict", {item["code"] for item in findings})

    def test_music_path_must_be_under_language_directory(self):
        findings = validate_track_metadata(self.track(path="station-id/intro.mp3"))
        self.assertIn("language_directory_mismatch", {item["code"] for item in findings})

    def test_required_metadata_is_not_invented(self):
        findings = validate_track_metadata(self.track(title="", artist=None, category=" "))
        codes = {item["code"] for item in findings}
        self.assertTrue({"missing_title", "missing_artist", "missing_category"} <= codes)

    def test_duration_must_be_positive_integer(self):
        for duration in (0, -1, 1.5, True, None):
            with self.subTest(duration=duration):
                findings = validate_track_metadata(self.track(duration_seconds=duration))
                self.assertIn("invalid_duration", {item["code"] for item in findings})


if __name__ == "__main__":
    unittest.main()
