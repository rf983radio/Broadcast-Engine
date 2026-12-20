import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stream_watchdog import HealthMachine, decode_sample, run_watchdog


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
        self.assertIn("0:a:0", self.command)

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


class WatchdogTests(unittest.TestCase):
    def test_records_transitions_and_atomic_status(self):
        results = iter([
            {"ok": True, "decoded_seconds": 8},
            RuntimeError("network"),
            RuntimeError("network"),
            {"ok": True, "decoded_seconds": 8},
            {"ok": True, "decoded_seconds": 8},
        ])
        def probe(*args):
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
                probe=lambda *args: (_ for _ in ()).throw(OSError("offline")),
                sleeper=lambda _: None, max_cycles=3,
            )
            lines = (Path(tmp) / "events.jsonl").read_text().splitlines()
            self.assertEqual(len(lines), 2)


if __name__ == "__main__":
    unittest.main()
