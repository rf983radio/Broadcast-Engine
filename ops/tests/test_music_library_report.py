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

    def codes(self, **updates):
        return {item["code"] for item in validate_track_metadata(self.track(**updates))}

    def test_valid_malayalam_track_metadata(self):
        self.assertEqual(validate_track_metadata(self.track()), [])

    def test_all_supported_languages_are_accepted(self):
        for language in ("ml", "ta", "hi", "en", "te"):
            with self.subTest(language=language):
                path = f"music/{language}/film/test.mp3"
                self.assertEqual(validate_track_metadata(
                    self.track(language=language, path=path)), [])

    def test_unknown_language_is_rejected(self):
        self.assertIn("unsupported_language", self.codes(language="kn"))

    def test_language_codes_must_be_canonical_lowercase(self):
        self.assertIn("unsupported_language", self.codes(language="ML"))

    def test_language_directory_must_match_metadata(self):
        self.assertIn("language_path_conflict", self.codes(language="ta"))

    def test_music_path_must_be_under_language_and_category_directories(self):
        self.assertIn("language_directory_mismatch",
                      self.codes(path="station-id/intro.mp3"))
        self.assertIn("language_directory_mismatch",
                      self.codes(path="music/ml/test.mp3"))

    def test_category_directory_must_match_catalogue(self):
        self.assertIn("category_path_conflict",
                      self.codes(path="music/ml/devotional/test.mp3"))

    def test_path_traversal_is_rejected(self):
        for path in (
            "music/ml/film/../../outside.mp3",
            "music/ml/film/../outside.mp3",
            "music//ml/film/test.mp3",
            "music/ml/./film/test.mp3",
            "music/ml/film/",
        ):
            with self.subTest(path=path):
                self.assertIn("unsafe_music_path", self.codes(path=path))

    def test_absolute_and_backslash_paths_are_rejected(self):
        for path in (
            "/var/lib/rf983/media/music/ml/film/test.mp3",
            "music\\ml\\film\\test.mp3",
            "music/ml/film/test.mp3\n",
        ):
            with self.subTest(path=path):
                codes = self.codes(path=path)
                self.assertTrue({"unsafe_music_path", "language_directory_mismatch"} & codes)

    def test_required_metadata_is_not_invented(self):
        codes = self.codes(title="", artist=None, category=" ")
        self.assertTrue({"missing_title", "missing_artist", "missing_category"} <= codes)

    def test_duration_must_be_positive_integer(self):
        for duration in (0, -1, 1.5, True, None):
            with self.subTest(duration=duration):
                self.assertIn("invalid_duration",
                              {item["code"] for item in validate_track_metadata(
                                  self.track(duration_seconds=duration))})


if __name__ == "__main__":
    unittest.main()
