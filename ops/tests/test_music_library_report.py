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
            "enabled": 1,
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

    def test_complete_report_passes_only_when_media_and_rights_pass(self):
        import tempfile
        from unittest.mock import patch
        from music_library_report import build_report

        track = self.track()
        catalogue = {
            "ok": True,
            "files": [{
                "path": track["path"], "ok": True, "codec": "mp3",
                "sample_rate": 44100, "channels": 2, "bit_rate": 192000,
                "sha256": "a" * 64,
            }],
            "summary": {"duplicate_groups": 0, "decoded": 1, "decode_failed": 0},
            "findings": [],
        }
        rights = {"ok": True, "summary": {"errors": 0}, "findings": []}
        with tempfile.TemporaryDirectory() as folder, patch(
            "music_library_report._read_tracks", return_value=[track]
        ), patch("music_library_report.audit_catalogue", return_value=catalogue), patch(
            "music_library_report.audit_rights", return_value=rights
        ):
            report = build_report(Path(folder) / "db.sqlite3", Path(folder) / "media",
                                  Path(folder) / "rights.json")
        self.assertTrue(report["music_library_ready"])
        self.assertFalse(report["broadcast_authorized"])
        self.assertEqual(report["summary"]["by_language"]["ml"], 1)
        self.assertEqual(report["tracks"][0]["sha256"], "a" * 64)

    def test_unsupported_media_profile_blocks_music_readiness(self):
        import tempfile
        from unittest.mock import patch
        from music_library_report import build_report

        track = self.track()
        catalogue = {
            "ok": True,
            "files": [{
                "path": track["path"], "ok": True, "codec": "ac3",
                "sample_rate": 96000, "channels": 6, "bit_rate": 64000,
            }],
            "summary": {"duplicate_groups": 0, "decoded": 1, "decode_failed": 0},
            "findings": [],
        }
        rights = {"ok": True, "summary": {"errors": 0}, "findings": []}
        with tempfile.TemporaryDirectory() as folder, patch(
            "music_library_report._read_tracks", return_value=[track]
        ), patch("music_library_report.audit_catalogue", return_value=catalogue), patch(
            "music_library_report.audit_rights", return_value=rights
        ):
            report = build_report(Path(folder) / "db.sqlite3", Path(folder) / "media",
                                  Path(folder) / "rights.json")
        self.assertFalse(report["music_library_ready"])
        codes = {item["code"] for item in report["findings"]}
        self.assertTrue({"unsupported_codec", "unsupported_sample_rate",
                         "unsupported_channel_count"} <= codes)

    def test_empty_enabled_music_inventory_is_a_blocker(self):
        import tempfile
        from unittest.mock import patch
        from music_library_report import build_report

        catalogue = {
            "ok": True, "files": [],
            "summary": {"duplicate_groups": 0, "decoded": 0, "decode_failed": 0},
            "findings": [],
        }
        rights = {"ok": True, "summary": {"errors": 0}, "findings": []}
        with tempfile.TemporaryDirectory() as folder, patch(
            "music_library_report._read_tracks", return_value=[]
        ), patch("music_library_report.audit_catalogue", return_value=catalogue), patch(
            "music_library_report.audit_rights", return_value=rights
        ):
            report = build_report(Path(folder) / "db.sqlite3", Path(folder) / "media",
                                  Path(folder) / "rights.json")
        self.assertFalse(report["music_library_ready"])
        self.assertIn("empty_music_library", {item["code"] for item in report["findings"]})

    def test_rights_failure_blocks_even_when_media_decode_passes(self):
        import tempfile
        from unittest.mock import patch
        from music_library_report import build_report

        track = self.track()
        catalogue = {
            "ok": True,
            "files": [{
                "path": track["path"], "ok": True, "codec": "mp3",
                "sample_rate": 44100, "channels": 2, "bit_rate": 192000,
            }],
            "summary": {"duplicate_groups": 0, "decoded": 1, "decode_failed": 0},
            "findings": [],
        }
        rights = {"ok": False, "summary": {"errors": 1},
                  "findings": [{"severity": "error", "code": "rights_missing"}]}
        with tempfile.TemporaryDirectory() as folder, patch(
            "music_library_report._read_tracks", return_value=[track]
        ), patch("music_library_report.audit_catalogue", return_value=catalogue), patch(
            "music_library_report.audit_rights", return_value=rights
        ):
            report = build_report(Path(folder) / "db.sqlite3", Path(folder) / "media",
                                  Path(folder) / "rights.json")
        self.assertFalse(report["music_library_ready"])
        self.assertIn("rights_missing", {item["code"] for item in report["findings"]})


if __name__ == "__main__":
    unittest.main()
