import json
import os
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
        self.payload = json.dumps({
            "streams": [{"codec_type": "audio", "codec_name": "mp3",
                         "sample_rate": "44100", "channels": 2}],
            "format": {"duration": "123.456"}
        })

    def tearDown(self):
        self.tmp.cleanup()

    @patch("media_validation.shutil.which", return_value="/usr/bin/ffprobe")
    @patch("media_validation.subprocess.run")
    def test_valid_audio_stream(self, run, _which):
        run.return_value = CompletedProcess([], 0, self.payload, "")
        result = inspect_media(self.media)
        self.assertTrue(result["ok"])
        self.assertEqual(result["codec"], "mp3")
        self.assertEqual(result["duration_seconds"], 123.456)
        self.assertFalse(result["full_decode"])
        self.assertNotIn(str(self.media), str(result))
        self.assertNotIn("password", str(result))
        self.assertTrue(run.call_args.kwargs["pass_fds"] or not Path("/proc/self/fd").exists())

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

    @patch("media_validation.shutil.which", return_value="/usr/bin/ffprobe")
    @patch("media_validation.subprocess.run")
    def test_multiple_audio_streams_are_rejected_as_ambiguous(self, run, _which):
        run.return_value = CompletedProcess([], 0, json.dumps({
            "streams": [
                {"codec_type": "audio", "codec_name": "mp3", "sample_rate": "44100", "channels": 2},
                {"codec_type": "audio", "codec_name": "aac", "sample_rate": "48000", "channels": 2},
            ],
            "format": {"duration": "123"}
        }), "")
        self.assertEqual(inspect_media(self.media)["reason"], "ambiguous_audio_streams")

    def test_empty_file_is_rejected_before_probe(self):
        self.media.write_bytes(b"")
        self.assertEqual(inspect_media(self.media)["reason"], "missing_or_empty")

    def test_unsupported_extension_is_rejected(self):
        file = self.media.with_suffix(".txt")
        file.write_text("not audio")
        self.assertEqual(inspect_media(file)["reason"], "unsupported_extension")

    def test_symlink_media_is_rejected(self):
        link = Path(self.tmp.name) / "linked.mp3"
        link.symlink_to(self.media)
        self.assertEqual(inspect_media(link)["reason"], "missing_or_unreadable")

    def test_directory_is_rejected(self):
        directory = Path(self.tmp.name) / "folder.mp3"
        directory.mkdir()
        self.assertEqual(inspect_media(directory)["reason"], "missing_or_empty")

    def test_timeout_is_bounded(self):
        for value in (0, 61, float("nan"), float("inf"), True):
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

    @patch("media_validation.shutil.which", return_value="/usr/bin/ffprobe")
    @patch("media_validation.subprocess.run")
    def test_expected_duration_mismatch_is_rejected(self, run, _which):
        run.return_value = CompletedProcess([], 0, self.payload, "")
        result = inspect_media(self.media, expected_duration_seconds=600)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "duration_mismatch")

    @patch("media_validation.shutil.which", side_effect=["/usr/bin/ffprobe", "/usr/bin/ffmpeg"])
    @patch("media_validation.subprocess.run")
    def test_full_decode_runs_bounded_ffmpeg_decode(self, run, _which):
        run.side_effect = [
            CompletedProcess([], 0, self.payload, ""),
            CompletedProcess([], 0, "", ""),
        ]
        result = inspect_media(self.media, full_decode=True, decode_timeout=300)
        self.assertTrue(result["ok"])
        self.assertTrue(result["full_decode"])
        self.assertEqual(run.call_count, 2)
        self.assertIn("-xerror", run.call_args.args[0])
        self.assertEqual(run.call_args.kwargs["timeout"], 300)

    @patch("media_validation.shutil.which", side_effect=["/usr/bin/ffprobe", "/usr/bin/ffmpeg"])
    @patch("media_validation.subprocess.run")
    def test_full_decode_failure_is_rejected(self, run, _which):
        run.side_effect = [
            CompletedProcess([], 0, self.payload, ""),
            CompletedProcess([], 1, "", "decoder error"),
        ]
        self.assertEqual(
            inspect_media(self.media, full_decode=True)["reason"], "full_decode_failed"
        )

    def test_decode_timeout_and_duration_policy_are_validated(self):
        with self.assertRaises(ValueError):
            inspect_media(self.media, full_decode=True, decode_timeout=7201)
        with self.assertRaises(ValueError):
            inspect_media(self.media, expected_duration_seconds=0)
        with (patch("media_validation.shutil.which", return_value="/usr/bin/ffprobe"),
              patch("media_validation.subprocess.run",
                    return_value=CompletedProcess([], 0, self.payload, ""))):
            self.assertTrue(inspect_media(
                self.media, duration_tolerance_seconds=0,
                expected_duration_seconds=123.456,
            )["ok"])


if __name__ == "__main__":
    unittest.main()
