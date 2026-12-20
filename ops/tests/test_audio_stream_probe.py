import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audio_stream_probe import probe_stream


class AudioStreamProbeTests(unittest.TestCase):
    def runner_for(self, *, decoded=20_000_000, returncode=0):
        def runner(command, **kwargs):
            self.command = command
            self.kwargs = kwargs
            return subprocess.CompletedProcess(
                command, returncode,
                stdout=f"out_time_us={decoded}\nprogress=end\n",
                stderr="",
            )
        return runner

    def test_success_requires_decoded_audio_duration(self):
        runner = self.runner_for()
        report = probe_stream(
            "https://radio.example/live", 20, 45,
            ffmpeg="/usr/bin/ffmpeg", runner=runner,
        )
        self.assertTrue(report["ok"])
        self.assertTrue(report["audio_decoded"])
        self.assertEqual(report["connections"], 1)
        self.assertIn("-map", self.command)
        self.assertIn("0:a:0", self.command)
        self.assertEqual(self.kwargs["timeout"], 50)

    def test_report_and_command_do_not_echo_url_credentials(self):
        secret_url = "https://radio.example/live?access_token=secret"
        runner = self.runner_for()
        report = probe_stream(
            secret_url, 20, 45, ffmpeg="ffmpeg", runner=runner
        )
        self.assertNotIn(secret_url, str(report))
        # The URL is necessarily passed to FFmpeg, but never copied into reports.
        self.assertIn(secret_url, self.command)

    def test_rejects_non_http_and_embedded_credentials(self):
        for url in (
            "file:///tmp/radio.mp3",
            "https://source:secret@radio.example/live",
            "https://radio.example/live#fragment",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                probe_stream(url, 20, 45, ffmpeg="ffmpeg", runner=self.runner_for())

    def test_rejects_invalid_time_bounds(self):
        with self.assertRaises(ValueError):
            probe_stream("https://radio.example/live", 0, 45, ffmpeg="ffmpeg", runner=self.runner_for())
        with self.assertRaises(ValueError):
            probe_stream("https://radio.example/live", 20, 20, ffmpeg="ffmpeg", runner=self.runner_for())

    def test_fails_when_decode_window_is_short(self):
        with self.assertRaisesRegex(RuntimeError, "ended or stalled"):
            probe_stream(
                "https://radio.example/live", 20, 45, ffmpeg="ffmpeg",
                runner=self.runner_for(decoded=5_000_000),
            )

    def test_fails_on_decoder_error_without_exposing_stderr(self):
        with self.assertRaisesRegex(RuntimeError, "exit 1"):
            probe_stream(
                "https://radio.example/live", 20, 45, ffmpeg="ffmpeg",
                runner=self.runner_for(returncode=1),
            )

    def test_fails_on_timeout(self):
        def timeout_runner(*args, **kwargs):
            raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])
        with self.assertRaises(TimeoutError):
            probe_stream(
                "https://radio.example/live", 20, 45, ffmpeg="ffmpeg",
                runner=timeout_runner,
            )


if __name__ == "__main__":
    unittest.main()
