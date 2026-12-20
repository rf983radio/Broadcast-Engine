import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from listener_load_test import run_load_test


class FakeResponse:
    status = 200
    headers = {"Content-Type": "audio/mpeg"}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size):
        return b"stream-bytes"[:size]


class ListenerLoadTests(unittest.TestCase):
    def test_concurrent_listener_smoke_test(self):
        count = 0
        lock = threading.Lock()

        def opener(request, timeout):
            nonlocal count
            with lock:
                count += 1
            return FakeResponse()

        report = run_load_test(
            "https://stream.example/live",
            listeners=4,
            timeout=3,
            opener=opener,
            clock=lambda: 1.0,
        )
        self.assertTrue(report["ok"])
        self.assertEqual(report["attempted_listeners"], 4)
        self.assertEqual(report["successful_listeners"], 4)
        self.assertEqual(count, 4)
        self.assertFalse(report["capacity_certified"])

    def test_listener_count_is_bounded(self):
        with self.assertRaises(ValueError):
            run_load_test("https://stream.example/live", listeners=101)

    def test_invalid_url_is_rejected(self):
        with self.assertRaises(ValueError):
            run_load_test("file:///tmp/audio")

    def test_read_size_is_bounded(self):
        with self.assertRaises(ValueError):
            run_load_test("https://stream.example/live", read_bytes=0)


if __name__ == "__main__":
    unittest.main()
