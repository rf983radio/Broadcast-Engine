import stat
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from listener_load_test import run_load_test, write_private_report, _SameOriginHTTPSRedirectHandler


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

    def test_report_is_atomic_owner_only_and_omits_listener_url(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "private" / "listeners.json"
            report = {"ok": True, "connections_opened": 5}
            write_private_report(target, report)
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
            rendered = target.read_text(encoding="utf-8")
            self.assertIn('"ok": true', rendered)
            self.assertNotIn("https://", rendered)

    def test_report_rejects_symlink_target(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            actual = root / "actual.json"
            actual.write_text("{}", encoding="utf-8")
            link = root / "link.json"
            link.symlink_to(actual)
            with self.assertRaisesRegex(ValueError, "symbolic link"):
                write_private_report(link, {"ok": True})

    def test_report_rejects_symlinked_parent_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            actual = root / "actual"
            actual.mkdir()
            alias = root / "alias"
            alias.symlink_to(actual, target_is_directory=True)
            target = alias / "listeners.json"
            with self.assertRaises(OSError):
                write_private_report(target, {"ok": True})
            self.assertFalse((actual / "listeners.json").exists())

    def test_report_rejects_non_regular_target(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "report.json"
            target.mkdir()
            with self.assertRaisesRegex(ValueError, "regular file"):
                write_private_report(target, {"ok": True})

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

    def test_only_canonical_https_urls_are_accepted(self):
        invalid_urls = (
            "http://stream.example/live",
            "https://user:secret@stream.example/live",
            "https://stream.example:8443/live",
            "https://stream.example:0/live",
            "https://stream.example/live?token=secret",
            "https://stream.example/live#fragment",
            "https:///live",
            "https://stream.example:invalid/live",
            " https://stream.example/live",
        )
        for url in invalid_urls:
            with self.subTest(url=url), self.assertRaises(ValueError):
                run_load_test(url)

    def test_invalid_url_is_rejected(self):
        with self.assertRaises(ValueError):
            run_load_test("file:///tmp/audio")

    def test_read_size_is_bounded(self):
        with self.assertRaises(ValueError):
            run_load_test("https://stream.example/live", read_bytes=0)

    def test_timeout_must_be_finite_and_bounded(self):
        for timeout in (0, -1, float("inf"), float("nan"), 61):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                run_load_test("https://stream.example/live", timeout=timeout)

    def test_redirect_handler_rejects_cross_origin_and_downgrade(self):
        handler = _SameOriginHTTPSRedirectHandler("https://stream.example/live")
        request = __import__("urllib.request", fromlist=["Request"]).Request(
            "https://stream.example/live"
        )
        self.assertIsNone(handler.redirect_request(
            request, None, 302, "Found", {}, "https://evil.example/collect"
        ))
        self.assertIsNone(handler.redirect_request(
            request, None, 302, "Found", {}, "http://stream.example/live"
        ))

    def test_redirect_handler_allows_same_origin_https_path(self):
        handler = _SameOriginHTTPSRedirectHandler("https://stream.example/live")
        request = __import__("urllib.request", fromlist=["Request"]).Request(
            "https://stream.example/live"
        )
        redirected = handler.redirect_request(
            request, None, 302, "Found", {}, "/radio.mp3"
        )
        self.assertEqual(redirected.full_url, "https://stream.example/radio.mp3")


if __name__ == "__main__":
    unittest.main()
