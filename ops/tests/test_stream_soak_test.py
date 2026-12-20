import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stream_soak_test import measure_stream


class Headers(dict):
    pass


class FakeResponse:
    status = 200
    headers = Headers({"Content-Type": "audio/mpeg"})

    def __init__(self):
        self.reads = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size):
        self.reads += 1
        return b"audio-bytes"


class Clock:
    def __init__(self):
        self.value = 0.0

    def __call__(self):
        self.value += 0.5
        return self.value


class StreamSoakTests(unittest.TestCase):
    def test_one_connection_reports_bytes_and_rate(self):
        response = FakeResponse()
        report = measure_stream(
            "https://stream.example/live", 1.0, 5.0,
            opener=lambda request, timeout: response,
            clock=Clock(),
        )
        self.assertTrue(report["ok"])
        self.assertEqual(report["connections"], 1)
        self.assertGreater(report["bytes_received"], 0)
        self.assertFalse(report["audio_decoded"])

    def test_invalid_url_is_rejected(self):
        with self.assertRaises(ValueError):
            measure_stream("file:///tmp/audio", 1, 5)

    def test_duration_is_bounded(self):
        with self.assertRaises(ValueError):
            measure_stream("https://stream.example/live", 90000, 5)

    def test_timeout_must_be_positive(self):
        with self.assertRaises(ValueError):
            measure_stream("https://stream.example/live", 1, 0)


if __name__ == "__main__":
    unittest.main()
