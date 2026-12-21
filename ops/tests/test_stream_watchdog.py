import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stream_watchdog import HealthMachine, decode_sample, run_watchdog, _silence_metrics, main


class HealthMachineTests(unittest.TestCase):
    def test_requires_consecutive_failures_and_recovery(self):
        machine = HealthMachine(failure_threshold=2, recovery_threshold=2)
        self.assertEqual(machine.observe(True)["to"], "healthy")
        self.assertEqual(machine.state, "healthy")
        self.assertEqual(machine.observe(False, "TimeoutError")["to"], "degraded")
        self.assertEqual(machine.observe(False, "TimeoutError")["to"], "offline")
        self.assertEqual(machine.observe(True)["to"], "recovering")
        self.assertEqual(machine.observe(True)["to"], "healthy")

    def test_thresholds_must_be_positive(self):
        with self.assertRaises(ValueError):
            HealthMachine(0, 1)
        with self.assertRaises(ValueError):
            HealthMachine(1, 0)


class DecodeSampleTests(unittest.TestCase):
    def test_decodes_required_audio_window(self):
        def runner(command, **kwargs):
            self.command = command
            return type("Result", (), {"returncode": 0, "stdout": "out_time_us=8000000\n", "stderr": ""})()
        result = decode_sample("https://radio.example/live", 8, 20,
                               ffmpeg="ffmpeg", runner=runner)
        self.assertTrue(result["audio_decoded"])
        self.assertTrue(result["silence_checked"])
        self.assertEqual(result["max_silence_seconds"], 0.0)
        self.assertIn("0:a:0", self.command)
        self.assertIn("silencedetect=noise=-50dB:d=0.5", self.command)

    def test_rejects_credentialed_or_non_http_urls(self):
        for url in ("file:///tmp/a.mp3", "https://user:pass@radio.example/live",
                    "https://radio.example/live#fragment"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                decode_sample(url, 8, 20, ffmpeg="ffmpeg")

    def test_short_decode_fails(self):
        def runner(*args, **kwargs):
            return type("Result", (), {"returncode": 0, "stdout": "out_time_us=1000000\n", "stderr": ""})()
        with self.assertRaisesRegex(RuntimeError, "ended or stalled"):
            decode_sample("https://radio.example/live", 8, 20,
                          ffmpeg="ffmpeg", runner=runner)

    def test_silence_parser_measures_closed_and_trailing_intervals(self):
        stderr = (
            "[silencedetect] silence_start: 1.000000\n"
            "[silencedetect] silence_end: 3.500000 | silence_duration: 2.500000\n"
            "[silencedetect] silence_start: 6.000000\n"
        )
        metrics = _silence_metrics(stderr, 8)
        self.assertEqual(metrics["silence_intervals"], 2)
        self.assertEqual(metrics["silence_seconds"], 4.5)
        self.assertEqual(metrics["max_silence_seconds"], 2.5)

    def test_long_silence_fails_even_when_ffmpeg_decodes_full_duration(self):
        def runner(*args, **kwargs):
            stderr = "[silencedetect] silence_start: 0.000000\n"
            stderr += "[silencedetect] silence_end: 6.000000 | silence_duration: 6.000000\n"
            return type("Result", (), {
                "returncode": 0, "stdout": "out_time_us=8000000\n", "stderr": stderr
            })()
        with self.assertRaisesRegex(RuntimeError, "excessive continuous silence"):
            decode_sample("https://radio.example/live", 8, 20,
                          runner=runner, max_silence_seconds=3)

    def test_trailing_full_sample_silence_fails_closed(self):
        def runner(*args, **kwargs):
            return type("Result", (), {
                "returncode": 0, "stdout": "out_time_us=8000000\n",
                "stderr": "[silencedetect] silence_start: 0.000000\n"
            })()
        with self.assertRaisesRegex(RuntimeError, "excessive continuous silence"):
            decode_sample("https://radio.example/live", 8, 20, runner=runner)


    def test_invalid_maximum_silence_is_rejected(self):
        for limit in (0, 0.1, 121):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                decode_sample("https://radio.example/live", 8, 20,
                              max_silence_seconds=limit)


class WatchdogTests(unittest.TestCase):
    def test_uses_shared_public_stream_environment_setting(self):
        with patch.dict(os.environ, {"RF983_PUBLIC_STREAM_URL": "https://radio.example/live"}, clear=True), patch("stream_watchdog.run_watchdog", return_value={"state": "healthy"}) as runner, patch("sys.argv", ["stream_watchdog"]):
            self.assertEqual(main(), 0)
            self.assertEqual(runner.call_args.args[0], "https://radio.example/live")

    def test_records_transitions_and_atomic_status(self):
        results = iter([
            {"ok": True, "decoded_seconds": 8},
            RuntimeError("network"),
            RuntimeError("network"),
            {"ok": True, "decoded_seconds": 8},
            {"ok": True, "decoded_seconds": 8},
        ])
        def probe(*args, **kwargs):
            value = next(results)
            if isinstance(value, Exception):
                raise value
            return value
        with tempfile.TemporaryDirectory() as tmp:
            status = Path(tmp) / "status.json"
            events = Path(tmp) / "events.jsonl"
            snapshot = run_watchdog(
                "https://radio.example/live", interval=1, sample_duration=8,
                timeout=20, status_path=str(status), event_path=str(events),
                probe=probe, sleeper=lambda _: None, max_cycles=5,
            )
            self.assertEqual(snapshot["state"], "healthy")
            self.assertEqual(snapshot["checks"], 5)
            records = [json.loads(line) for line in events.read_text().splitlines()]
            self.assertEqual([item["to"] for item in records],
                             ["healthy", "degraded", "offline", "recovering", "healthy"])
            self.assertEqual(status.stat().st_mode & 0o777, 0o600)

    def test_no_event_for_repeated_same_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_watchdog(
                "https://radio.example/live", interval=1, sample_duration=8,
                timeout=20, failure_threshold=2,
                status_path=str(Path(tmp) / "status.json"),
                event_path=str(Path(tmp) / "events.jsonl"),
                probe=lambda *args, **kwargs: (_ for _ in ()).throw(OSError("offline")),
                sleeper=lambda _: None, max_cycles=3,
            )
            lines = (Path(tmp) / "events.jsonl").read_text().splitlines()
            self.assertEqual(len(lines), 2)


if __name__ == "__main__":
    unittest.main()
