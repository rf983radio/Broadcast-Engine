import subprocess
import sys
import socket
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stream_audio_decode import decode_listener_sample


class FakeResponse:
    status = 200
    headers = {"Content-Type": "audio/mpeg"}

    def __init__(self, chunks=None, final_url="https://stream.rf983.com/stream", status=200):
        self.chunks = list(chunks if chunks is not None else [b"x" * 8192])
        self.final_url = final_url
        self.status = status
        self.read_total = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def getcode(self):
        return self.status

    def geturl(self):
        return self.final_url

    def read(self, size):
        if not self.chunks:
            return b""
        chunk = self.chunks.pop(0)
        self.read_total += len(chunk)
        return chunk[:size]


class AudioDecodeProbeTests(unittest.TestCase):
    def setUp(self):
        self.dns = patch(
            "stream_soak_test.socket.getaddrinfo",
            return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
        )
        self.dns.start()
        self.addCleanup(self.dns.stop)

    def probe(self, response=None, decoder=None, **kwargs):
        response = response or FakeResponse()
        return decode_listener_sample(
            "https://stream.rf983.com/stream",
            opener=lambda request, timeout: response,
            decoder=decoder or (lambda *args, **options: SimpleNamespace(returncode=0)),
            **kwargs,
        )

    def test_valid_sample_is_independently_decoded(self):
        report = self.probe()
        self.assertTrue(report["ok"])
        self.assertTrue(report["audio_decoded"])
        self.assertFalse(report["whole_stream_certified"])
        self.assertFalse(report["capacity_certified"])
        self.assertEqual(report["sample_bytes"], 8192)

    def test_ffmpeg_receives_audio_only_mapping_and_bounded_input(self):
        captured = {}
        def decoder(command, **kwargs):
            captured["command"] = command
            captured["input"] = kwargs["input"]
            captured["timeout"] = kwargs["timeout"]
            return SimpleNamespace(returncode=0)
        report = self.probe(decoder=decoder, max_bytes=4096)
        self.assertIn("0:a:0", captured["command"])
        self.assertEqual(len(captured["input"]), 4096)
        self.assertEqual(captured["timeout"], 20)
        self.assertTrue(report["sample_limit_reached"])

    def test_nonzero_decoder_exit_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "could not decode"):
            self.probe(decoder=lambda *args, **kwargs: SimpleNamespace(returncode=1))

    def test_decoder_timeout_fails_closed(self):
        def timeout(*args, **kwargs):
            raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])
        with self.assertRaisesRegex(ValueError, "exceeded"):
            self.probe(decoder=timeout)

    def test_short_sample_is_rejected_before_decoder(self):
        response = FakeResponse(chunks=[b"short"])
        with self.assertRaisesRegex(ValueError, "too short"):
            self.probe(response=response, decoder=lambda *args, **kwargs: self.fail("decoder must not run"))

    def test_html_content_type_is_rejected(self):
        response = FakeResponse()
        response.headers = {"Content-Type": "text/html"}
        with self.assertRaisesRegex(ValueError, "Content-Type"):
            self.probe(response=response)

    def test_cross_host_final_response_is_rejected(self):
        response = FakeResponse(final_url="https://attacker.example/stream")
        with self.assertRaisesRegex(ValueError, "original public hostname"):
            self.probe(response=response)

    def test_non_success_http_status_is_rejected(self):
        response = FakeResponse(status=503)
        with self.assertRaisesRegex(ValueError, "HTTP 503"):
            self.probe(response=response)

    def test_sample_and_timeout_limits_are_enforced(self):
        for kwargs in (
            {"max_bytes": 1024},
            {"max_bytes": 20 * 1024 * 1024},
            {"network_timeout": float("inf")},
            {"max_download_seconds": 121},
            {"max_download_seconds": True},
            {"decoder_timeout": 61},
            {"decoder_timeout": True},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.probe(**kwargs)

    def test_download_deadline_fails_before_another_read(self):
        class Clock:
            def __init__(self):
                self.values = iter((0.0, 1.1))
            def __call__(self):
                return next(self.values)
        response = FakeResponse()
        with self.assertRaisesRegex(ValueError, "download exceeded"):
            self.probe(response=response, max_download_seconds=1, clock=Clock())
        self.assertEqual(response.read_total, 0)

    def test_plain_http_and_credentials_are_rejected(self):
        for url in (
            "http://stream.rf983.com/stream",
            "https://user:pass@stream.rf983.com/stream",
            "https://stream.rf983.com/stream?token=secret",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                decode_listener_sample(url)


if __name__ == "__main__":
    unittest.main()
