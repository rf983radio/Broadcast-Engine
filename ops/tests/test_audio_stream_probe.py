import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audio_stream_probe import _silence_metrics, probe_stream
from stream_identity import endpoint_fingerprint


class AudioStreamProbeTests(unittest.TestCase):
    def runner_for(self, *, decoded=20_000_000, returncode=0, stderr=""):
        def runner(command, **kwargs):
            self.command = command
            self.kwargs = kwargs
            return subprocess.CompletedProcess(
                command, returncode,
                stdout=f"out_time_us={decoded}\nprogress=end\n",
                stderr=stderr,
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
        self.assertEqual(report["endpoint_fingerprint"], endpoint_fingerprint("https://radio.example/live"))
        self.assertIn("-map", self.command)
        self.assertIn("0:a:0", self.command)
        self.assertEqual(self.kwargs["timeout"], 50)
        self.assertTrue(report["silence_checked"])
        self.assertEqual(report["max_silence_seconds"], 0)
        self.assertIn("silencedetect=noise=-50dB:d=0.5", self.command)
        self.assertIn("-protocol_whitelist", self.command)
        self.assertEqual(
            self.command[self.command.index("-protocol_whitelist") + 1],
            "https,tcp,tls,crypto",
        )

    def test_public_probe_forbids_http_protocol_for_redirects(self):
        runner = self.runner_for()
        probe_stream(
            "https://radio.example/live", 20, 45,
            ffmpeg="ffmpeg", runner=runner,
        )
        protocols = self.command[self.command.index("-protocol_whitelist") + 1].split(",")
        self.assertIn("https", protocols)
        self.assertNotIn("http", protocols)

    def test_continuous_silence_fails_even_when_audio_decodes(self):
        runner = self.runner_for(stderr=(
            "[silencedetect] silence_start: 1.000\n"
            "[silencedetect] silence_end: 5.000 | silence_duration: 4.000\n"
        ))
        report = probe_stream(
            "https://radio.example/live", 20, 45,
            ffmpeg="ffmpeg", runner=runner,
        )
        self.assertTrue(report["audio_decoded"])
        self.assertFalse(report["ok"])
        self.assertEqual(report["max_silence_seconds"], 4.0)
        self.assertEqual(report["failure_reason"], "excessive_continuous_silence")

    def test_trailing_silence_is_included(self):
        report = _silence_metrics("silence_start: 17.000\n", 20)
        self.assertEqual(report["max_silence_seconds"], 3.0)
        self.assertEqual(report["silence_seconds"], 3.0)

    def test_custom_silence_limit_is_enforced(self):
        with self.assertRaises(ValueError):
            probe_stream(
                "https://radio.example/live", 20, 45, ffmpeg="ffmpeg",
                runner=self.runner_for(), max_silence_seconds=0.1,
            )

    def test_rejects_boolean_or_non_finite_silence_threshold(self):
        for value in (True, float("nan"), float("inf"), 121):
            with self.subTest(value=value), self.assertRaises(ValueError):
                probe_stream(
                    "https://radio.example/live", 20, 45, ffmpeg="ffmpeg",
                    runner=self.runner_for(), max_silence_seconds=value,
                )

    def test_report_and_command_do_not_echo_url_credentials(self):
        secret_url = "https://radio.example/live?access_token=secret"
        with self.assertRaisesRegex(ValueError, "query string"):
            probe_stream(
                secret_url, 20, 45, ffmpeg="ffmpeg", runner=self.runner_for()
            )

    def test_rejects_non_http_and_embedded_credentials(self):
        for url in (
            "file:///tmp/radio.mp3",
            "http://radio.example/live",
            "https://source:secret@radio.example/live",
            "https://radio.example/live#fragment",
            "https://radio.example:8443/live",
            "https://radio.example:99999/live",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                probe_stream(url, 20, 45, ffmpeg="ffmpeg", runner=self.runner_for())

    def test_rejects_invalid_time_bounds(self):
        with self.assertRaises(ValueError):
            probe_stream("https://radio.example/live", 0, 45, ffmpeg="ffmpeg", runner=self.runner_for())
        with self.assertRaises(ValueError):
            probe_stream("https://radio.example/live", 20, 20, ffmpeg="ffmpeg", runner=self.runner_for())

    def test_rejects_non_finite_or_boolean_duration(self):
        for value in (True, False, float("nan"), float("inf"), float("-inf"), "20", None):
            with self.subTest(duration=value), self.assertRaises(ValueError):
                probe_stream(
                    "https://radio.example/live", value, 45,
                    ffmpeg="ffmpeg", runner=self.runner_for(),
                )

    def test_rejects_non_finite_or_boolean_timeout(self):
        for value in (True, False, float("nan"), float("inf"), float("-inf"), "45", None):
            with self.subTest(timeout=value), self.assertRaises(ValueError):
                probe_stream(
                    "https://radio.example/live", 20, value,
                    ffmpeg="ffmpeg", runner=self.runner_for(),
                )

    def test_rejects_empty_or_non_string_stream_url(self):
        for value in ("", "   ", None, True):
            with self.subTest(url=value), self.assertRaises(ValueError):
                probe_stream(
                    value, 20, 45, ffmpeg="ffmpeg", runner=self.runner_for(),
                )

    def test_accepts_near_24_hour_decode_window(self):
        runner = self.runner_for(decoded=86400 * 1_000_000)
        report = probe_stream(
            "https://radio.example/live", 86400, 86415,
            ffmpeg="ffmpeg", runner=runner,
        )
        self.assertTrue(report["ok"])
        self.assertEqual(report["duration_requested_seconds"], 86400)
        self.assertEqual(self.kwargs["timeout"], 86420)

    def test_rejects_decode_window_over_24_hours(self):
        with self.assertRaises(ValueError):
            probe_stream("https://radio.example/live", 86401, 86420, ffmpeg="ffmpeg", runner=self.runner_for())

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
