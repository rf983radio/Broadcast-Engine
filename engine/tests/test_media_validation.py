import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from subprocess import CompletedProcess, TimeoutExpired

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from media_validation import inspect_media


class MediaValidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.media = Path(self.tmp.name) / "song.mp3"
        self.media.write_bytes(b"fixture")

    def tearDown(self):
        self.tmp.cleanup()

    @patch("media_validation.shutil.which", return_value="/usr/bin/ffprobe")
    @patch("media_validation.subprocess.run")
    def test_valid_audio_stream(self, run, _which):
        run.return_value = CompletedProcess([], 0, json.dumps({
            "streams": [{"codec_type": "audio", "codec_name": "mp3",
                         "sample_rate": "44100", "channels": 2}],
            "format": {"duration": "123.456"}
        }), "")
        result = inspect_media(self.media)
        self.assertTrue(result["ok"])
        self.assertEqual(result["codec"], "mp3")
        self.assertEqual(result["duration_seconds"], 123.456)
        self.assertNotIn(str(self.media), str(result))
        self.assertNotIn("password", str(result))

    @patch("media_validation.shutil.which", return_value=None)
    def test_missing_ffprobe_is_reported_as_unavailable(self, _which):
        self.assertEqual(inspect_media(self.media)["reason"], "ffprobe_not_installed")

    @patch("media_validation.shutil.which", return_value="/usr/bin/ffprobe")
    @patch("media_validation.subprocess.run")
    def test_corrupt_media_is_rejected(self, run, _which):
        run.return_value = CompletedProcess([], 1, "", "private path in stderr")
        result = inspect_media(self.media)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "decode_probe_failed")
        self.assertNotIn("private path", str(result))

    @patch("media_validation.shutil.which", return_value="/usr/bin/ffprobe")
    @patch("media_validation.subprocess.run")
    def test_media_without_audio_stream_is_rejected(self, run, _which):
        run.return_value = CompletedProcess([], 0, '{"streams":[],"format":{"duration":"1"}}', "")
        self.assertEqual(inspect_media(self.media)["reason"], "no_audio_stream")

    def test_empty_file_is_rejected_before_probe(self):
        self.media.write_bytes(b"")
        self.assertEqual(inspect_media(self.media)["reason"], "missing_or_empty")

    def test_unsupported_extension_is_rejected(self):
        file = self.media.with_suffix(".txt")
        file.write_text("not audio")
        self.assertEqual(inspect_media(file)["reason"], "unsupported_extension")

    def test_timeout_is_bounded(self):
        for value in (0, 61, float("nan"), float("inf")):
            with self.subTest(timeout=value), self.assertRaises(ValueError):
                inspect_media(self.media, timeout=value)

    @patch("media_validation.shutil.which", return_value="/usr/bin/ffprobe")
    @patch("media_validation.subprocess.run", side_effect=TimeoutExpired("ffprobe", 8))
    def test_probe_timeout_is_reported_without_stderr(self, _run, _which):
        result = inspect_media(self.media)
        self.assertEqual(result["reason"], "probe_timeout")
        self.assertNotIn(str(self.media), str(result))

    @patch("media_validation.shutil.which", return_value="/usr/bin/ffprobe")
    @patch("media_validation.subprocess.run")
    def test_non_finite_duration_is_rejected(self, run, _which):
        run.return_value = CompletedProcess([], 0, json.dumps({
            "streams": [{"codec_type": "audio", "codec_name": "mp3",
                         "sample_rate": "44100", "channels": 2}],
            "format": {"duration": "NaN"}
        }), "")
        self.assertEqual(inspect_media(self.media)["reason"], "invalid_audio_properties")


if __name__ == "__main__":
    unittest.main()
