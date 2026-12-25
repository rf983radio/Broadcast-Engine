import os
import stat
import sys
import tempfile
import unittest
import socket
from unittest.mock import patch
from pathlib import Path
from urllib.request import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stream_soak_test import (
    DEFAULT_MIN_KBIT_S,
    HTTPSOnlyRedirectHandler,
    measure_stream,
    write_private_report,
)
from stream_identity import endpoint_fingerprint


class FakeResponse:
    status = 200
    headers = {"Content-Type": "audio/mpeg"}

    def __init__(self, content_type=None, chunks=None, final_url="https://stream.rf983.com/stream"):
        self.reads = 0
        self.repeat = chunks is None
        self.chunks = list(chunks) if chunks is not None else [b"audio-bytes"]
        self.content_type = content_type
        self.final_url = final_url
        if content_type is not None:
            self.headers = {"Content-Type": content_type}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def geturl(self):
        return self.final_url

    def read(self, size):
        self.reads += 1
        if self.chunks:
            return self.chunks.pop(0)
        return b"audio-bytes" if self.repeat else b""


class Clock:
    def __init__(self):
        self.value = 0.0

    def __call__(self):
        self.value += 0.5
        return self.value


class StreamSoakTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dns_patcher = patch(
            "stream_soak_test.socket.getaddrinfo",
            return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                          ("93.184.216.34", 443))],
        )
        cls.dns_patcher.start()

    @classmethod
    def tearDownClass(cls):
        cls.dns_patcher.stop()

    def test_one_connection_reports_audio_type_bytes_rate_and_threshold(self):
        response = FakeResponse()
        report = measure_stream(
            "https://stream.rf983.com/stream", 1.0, 5.0,
            opener=lambda request, timeout: response,
            clock=Clock(), min_kbit_s=0.01,
        )
        self.assertTrue(report["ok"])
        self.assertEqual(report["connections"], 1)
        self.assertGreater(report["bytes_received"], 0)
        self.assertEqual(report["content_type"], "audio/mpeg")
        self.assertFalse(report["audio_decoded"])
        self.assertTrue(report["public_dns_verified"])
        self.assertEqual(report["endpoint_fingerprint"], endpoint_fingerprint("https://stream.rf983.com/stream"))
        self.assertEqual(report["minimum_kbit_s"], 0.01)

    def test_ogg_and_audio_types_are_accepted(self):
        for media_type in ("application/ogg", "application/x-ogg", "audio/aac"):
            with self.subTest(media_type=media_type):
                report = measure_stream(
                    "https://stream.rf983.com/stream", 1, 5,
                    opener=lambda request, timeout: FakeResponse(media_type),
                    clock=Clock(), min_kbit_s=0.01,
                )
                self.assertTrue(report["ok"])

    def test_generic_binary_content_type_is_not_audio_evidence(self):
        with self.assertRaisesRegex(ValueError, "Content-Type"):
            measure_stream(
                "https://stream.rf983.com/stream", 1, 5,
                opener=lambda request, timeout: FakeResponse("application/octet-stream"),
                clock=Clock(), min_kbit_s=0.01,
            )

    def test_html_response_is_rejected_even_when_bytes_are_delivered(self):
        with self.assertRaisesRegex(ValueError, "Content-Type"):
            measure_stream(
                "https://stream.rf983.com/stream", 1, 5,
                opener=lambda request, timeout: FakeResponse("text/html"),
                clock=Clock(), min_kbit_s=0.01,
            )

    def test_json_response_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Content-Type"):
            measure_stream(
                "https://stream.rf983.com/stream", 1, 5,
                opener=lambda request, timeout: FakeResponse("application/json"),
                clock=Clock(), min_kbit_s=0.01,
            )
 
    def test_malformed_audio_media_types_are_rejected(self):
        for media_type in ("audio/", "audio /mpeg", "/mpeg", "audio/mpeg junk",
                           "audio/mpeg\\ntext", "audio\\\\/mpeg",
                           "audio/mpeg; charset=utf-8", " Audio/mpeg", "Audio/MPEG",
                           "application/ogg; charset=utf-8"):
            with self.subTest(media_type=media_type):
                with self.assertRaisesRegex(ValueError, "Content-Type"):
                    measure_stream(
                        "https://stream.rf983.com/stream", 1, 5,
                        opener=lambda request, timeout: FakeResponse(media_type),
                        clock=Clock(), min_kbit_s=0.01,
                    )

    def test_redirect_result_must_remain_credential_free_standard_https(self):
        targets = (
            "http://stream.rf983.com/stream",
            "https://user:pass@stream.rf983.com/stream",
            "https://stream.rf983.com:8443/stream",
            "https://stream.rf983.com/stream?token=secret",
            "https://stream.rf983.com/stream#fragment",
        )
        for target in targets:
            with self.subTest(target=target):
                with self.assertRaisesRegex(ValueError, "credential-free standard HTTPS"):
                    measure_stream(
                        "https://stream.rf983.com/stream", 1, 5,
                        opener=lambda request, timeout: FakeResponse(final_url=target),
                        clock=Clock(), min_kbit_s=0.01,
                    )

    def test_redirect_handler_rejects_downgrade_and_unsafe_targets(self):
        handler = HTTPSOnlyRedirectHandler("stream.rf983.com")
        request = Request("https://stream.rf983.com/stream")
        for target in (
            "http://stream.rf983.com/stream",
            "https://user:pass@stream.rf983.com/stream",
            "https://stream.rf983.com:8443/stream",
            "https://stream.rf983.com/stream?token=secret",
            "https://stream.rf983.com/stream#fragment",
        ):
            with self.subTest(target=target):
                with self.assertRaises(ValueError):
                    handler.redirect_request(request, None, 302, "Found", {}, target)


    def test_mixed_public_and_private_dns_answers_are_rejected(self):
        with patch("stream_soak_test.socket.getaddrinfo", return_value=[
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443)),
        ]):
            with self.assertRaisesRegex(ValueError, "globally routable"):
                measure_stream(
                    "https://stream.rf983.com/stream", 1, 5,
                    opener=lambda request, timeout: self.fail("network opener must not run"),
                    clock=Clock(), min_kbit_s=0.01,
                )

    def test_empty_dns_answer_is_rejected(self):
        with patch("stream_soak_test.socket.getaddrinfo", return_value=[]):
            with self.assertRaisesRegex(ValueError, "globally routable"):
                measure_stream("https://stream.rf983.com/stream", 1, 5)

    def test_cross_host_redirect_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "original public hostname"):
            measure_stream(
                "https://stream.rf983.com/stream", 1, 5,
                opener=lambda request, timeout: FakeResponse(
                    final_url="https://attacker.example/stream"
                ),
                clock=Clock(), min_kbit_s=0.01,
            )

    def test_invalid_urls_are_rejected(self):
        for url in (
            "file:///tmp/audio", "http://stream.rf983.com/stream",
            "https://user:pass@stream.rf983.com/stream",
            "https://stream.rf983.com/stream?token=secret",
            "https://stream.rf983.com:8443/stream",
        ):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    measure_stream(url, 1, 5)

    def test_duration_is_bounded_and_finite(self):
        for duration in (90000, float("nan"), float("inf"), True):
            with self.subTest(duration=duration):
                with self.assertRaises(ValueError):
                    measure_stream("https://stream.rf983.com/stream", duration, 5)

    def test_timeout_must_be_positive_and_finite(self):
        for timeout in (0, float("nan"), float("inf"), True):
            with self.subTest(timeout=timeout):
                with self.assertRaises(ValueError):
                    measure_stream("https://stream.rf983.com/stream", 1, timeout)

    def test_minimum_throughput_is_validated(self):
        for value in (0, -1, float("nan"), float("inf"), True, 100001):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    measure_stream("https://stream.rf983.com/stream", 1, 5, min_kbit_s=value)

    def test_stream_ending_before_duration_is_rejected(self):
        response = FakeResponse(chunks=[b""])
        with self.assertRaisesRegex(ValueError, "ended before"):
            measure_stream(
                "https://stream.rf983.com/stream", 1, 5,
                opener=lambda request, timeout: response,
                clock=Clock(), min_kbit_s=0.01,
            )

    def test_stream_with_insufficient_throughput_is_rejected(self):
        response = FakeResponse(chunks=[b"x"])
        with self.assertRaisesRegex(ValueError, "below the configured minimum"):
            measure_stream(
                "https://stream.rf983.com/stream", 1, 5,
                opener=lambda request, timeout: response,
                clock=Clock(),
            )

    def test_default_minimum_is_explicit_and_conservative(self):
        self.assertEqual(DEFAULT_MIN_KBIT_S, 16.0)

    def test_report_is_atomic_owner_only_and_does_not_include_listener_url(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "private" / "soak.json"
            report = {"ok": True, "bytes_received": 123, "audio_decoded": False}
            write_private_report(target, report)
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
            self.assertEqual(target.read_text(encoding="utf-8").count("https://"), 0)
            self.assertIn('"ok": true', target.read_text(encoding="utf-8"))

    def test_report_rejects_symlink_target(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            actual = root / "actual.json"
            actual.write_text("{}", encoding="utf-8")
            link = root / "link.json"
            link.symlink_to(actual)
            with self.assertRaisesRegex(ValueError, "symbolic link"):
                write_private_report(link, {"ok": True})


if __name__ == "__main__":
    unittest.main()
