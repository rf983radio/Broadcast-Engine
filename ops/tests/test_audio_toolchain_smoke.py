import json
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audio_toolchain_smoke import run_smoke


class AudioToolchainSmokeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.commands = []

    def tearDown(self):
        self.temp.cleanup()

    def run_ok(self, args, **kwargs):
        self.commands.append(args)
        result = Mock(returncode=0, stdout="", stderr="")
        if args[0] == "ffmpeg":
            Path(args[-1]).write_bytes(b"synthetic-mp3")
        else:
            result.stdout = json.dumps({"streams": [{
                "codec_name": "mp3", "sample_rate": "44100", "channels": 2,
            }]})
        return result

    def smoke(self, runner=None, **kwargs):
        return run_smoke(
            ffmpeg="ffmpeg", ffprobe="ffprobe",
            run=runner or self.run_ok,
            temp_directory=lambda **options: self.temp,
            **kwargs,
        )

    def test_realistic_encode_and_probe_contract_passes(self):
        report = self.smoke()
        self.assertTrue(report["ok"])
        self.assertEqual(report["summary"], {"passed": 4, "failed": 0, "total": 4})
        self.assertEqual(len(self.commands), 2)
        self.assertIn("libmp3lame", self.commands[0])
        self.assertIn("ffprobe", self.commands[1][0])

    def test_missing_ffmpeg_fails_closed(self):
        with patch("audio_toolchain_smoke.shutil.which", return_value=None):
            report = run_smoke(ffmpeg=None, ffprobe="ffprobe", run=self.run_ok,
                               temp_directory=lambda **options: self.temp)
        self.assertFalse(report["ok"])
        self.assertIn("ffmpeg_available", {item["name"] for item in report["checks"]})

    def test_encoder_failure_stops_before_probe(self):
        def failed(args, **kwargs):
            return Mock(returncode=1, stdout="", stderr="failure")
        report = self.smoke(runner=failed)
        self.assertFalse(report["ok"])
        self.assertEqual(len(report["checks"]), 3)
        self.assertFalse(report["checks"][-1]["ok"])

    def test_empty_encoder_output_fails(self):
        def empty(args, **kwargs):
            return Mock(returncode=0, stdout="", stderr="")
        report = self.smoke(runner=empty)
        self.assertFalse(report["ok"])
        self.assertEqual(report["checks"][-1]["name"], "mp3_encode_roundtrip")
        self.assertFalse(report["checks"][-1]["ok"])

    def test_probe_rejects_wrong_codec(self):
        def wrong_codec(args, **kwargs):
            if args[0] == "ffmpeg":
                Path(args[-1]).write_bytes(b"not-empty")
                return Mock(returncode=0, stdout="", stderr="")
            return Mock(returncode=0, stdout=json.dumps({"streams": [{
                "codec_name": "aac", "sample_rate": "44100", "channels": 2,
            }]}), stderr="")
        report = self.smoke(runner=wrong_codec)
        self.assertFalse(report["ok"])
        self.assertFalse(report["checks"][-1]["ok"])

    def test_probe_rejects_malformed_json_and_failure(self):
        def malformed(args, **kwargs):
            if args[0] == "ffmpeg":
                Path(args[-1]).write_bytes(b"mp3")
                return Mock(returncode=0, stdout="", stderr="")
            return Mock(returncode=1, stdout="{", stderr="bad")
        report = self.smoke(runner=malformed)
        self.assertFalse(report["ok"])
        self.assertFalse(report["checks"][-1]["ok"])


if __name__ == "__main__":
    unittest.main()
