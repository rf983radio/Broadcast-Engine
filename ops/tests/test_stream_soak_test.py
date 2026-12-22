import sys
import unittest
from pathlib import Path
from urllib.request import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stream_soak_test import HTTPSOnlyRedirectHandler, measure_stream


class FakeResponse:
    status = 200
    headers = {"Content-Type": "audio/mpeg; charset=binary"}

    def __init__(self, content_type=None, chunks=None, final_url="https://stream.example/live"):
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
    def test_one_connection_reports_audio_type_bytes_and_rate(self):
        response = FakeResponse()
        report = measure_stream(
            "https://stream.example/live", 1.0, 5.0,
            opener=lambda request, timeout: response,
            clock=Clock(),
        )
        self.assertTrue(report["ok"])
        self.assertEqual(report["connections"], 1)
        self.assertGreater(report["bytes_received"], 0)
        self.assertEqual(report["content_type"], "audio/mpeg")
        self.assertFalse(report["audio_decoded"])

    def test_ogg_and_octet_stream_types_are_accepted(self):
        for media_type in ("application/ogg", "application/octet-stream", "audio/aac"):
            with self.subTest(media_type=media_type):
                report = measure_stream(
                    "https://stream.example/live", 1, 5,
                    opener=lambda request, timeout: FakeResponse(media_type),
                    clock=Clock(),
                )
                self.assertTrue(report["ok"])

    def test_html_response_is_rejected_even_when_bytes_are_delivered(self):
        with self.assertRaisesRegex(ValueError, "Content-Type"):
            measure_stream(
                "https://stream.example/live", 1, 5,
                opener=lambda request, timeout: FakeResponse("text/html"),
                clock=Clock(),
            )

    def test_json_response_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Content-Type"):
            measure_stream(
                "https://stream.example/live", 1, 5,
                opener=lambda request, timeout: FakeResponse("application/json"),
                clock=Clock(),
            )

    def test_redirect_result_must_remain_https(self):
        with self.assertRaisesRegex(ValueError, "credential-free HTTPS"):
            measure_stream(
                "https://stream.example/live", 1, 5,
                opener=lambda request, timeout: FakeResponse(final_url="http://stream.example/live"),
                clock=Clock(),
            )

    def test_redirect_handler_rejects_downgrade_and_credentials(self):
        handler = HTTPSOnlyRedirectHandler()
        request = Request("https://stream.example/live")
        for target in ("http://stream.example/live", "https://user:pass@stream.example/live",
                       "https://stream.example:8443/live"):
            with self.subTest(target=target):
                with self.assertRaises(ValueError):
                    handler.redirect_request(request, None, 302, "Found", {}, target)

    def test_invalid_urls_are_rejected(self):
        for url in ("file:///tmp/audio", "http://stream.example/live",
                    "https://user:pass@stream.example/live",
                    "https://stream.example/live?token=secret",
                    "https://stream.example:8443/live"):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    measure_stream(url, 1, 5)

    def test_duration_is_bounded_and_finite(self):
        for duration in (90000, float("nan"), float("inf"), True):
            with self.subTest(duration=duration):
                with self.assertRaises(ValueError):
                    measure_stream("https://stream.example/live", duration, 5)

    def test_timeout_must_be_positive_and_finite(self):
        for timeout in (0, float("nan"), float("inf"), True):
            with self.subTest(timeout=timeout):
                with self.assertRaises(ValueError):
                    measure_stream("https://stream.example/live", 1, timeout)

    def test_stream_ending_before_duration_is_rejected(self):
        response = FakeResponse(chunks=[b""])
        with self.assertRaisesRegex(ValueError, "ended before"):
            measure_stream(
                "https://stream.example/live", 1, 5,
                opener=lambda request, timeout: response,
                clock=Clock(),
            )


if __name__ == "__main__":
    unittest.main()
