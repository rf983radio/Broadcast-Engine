import os
import stat
import sys
import tempfile
import threading
import socket
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from listener_load_test import (
    run_load_test, _SameOriginHTTPSRedirectHandler, write_private_report, main,
)
from stream_identity import endpoint_fingerprint


class FakeResponse:
    status = 200

    def __init__(self, content_type="audio/mpeg", payload=b"stream-bytes"):
        self.headers = {"Content-Type": content_type}
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size):
        return self.payload[:size]


class ListenerLoadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dns_patcher = patch(
            "listener_load_test.socket.getaddrinfo",
            return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                          ("93.184.216.34", 443))],
        )
        cls.dns_patcher.start()

    @classmethod
    def tearDownClass(cls):
        cls.dns_patcher.stop()

    def test_concurrent_listener_smoke_test(self):
        count = 0
        lock = threading.Lock()

        def opener(request, timeout):
            nonlocal count
            with lock:
                count += 1
            return FakeResponse()

        report = run_load_test(
            "https://stream.rf983.com/live",
            listeners=4,
            timeout=3,
            opener=opener,
            clock=lambda: 1.0,
        )
        self.assertTrue(report["ok"])
        self.assertEqual(report["attempted_listeners"], 4)
        self.assertEqual(report["successful_listeners"], 4)
        self.assertEqual(count, 4)
        self.assertEqual(report["content_types"], ["audio/mpeg"])
        self.assertEqual(report["endpoint_fingerprint"], endpoint_fingerprint("https://stream.rf983.com/live"))
        self.assertFalse(report["capacity_certified"])
        self.assertTrue(report["public_dns_verified"])

    def test_html_success_page_is_not_accepted_as_stream_audio(self):
        report = run_load_test(
            "https://stream.rf983.com/live", listeners=2,
            opener=lambda *_args, **_kwargs: FakeResponse("text/html"),
            clock=lambda: 1.0,
        )
        self.assertFalse(report["ok"])
        self.assertEqual(report["successful_listeners"], 0)
        self.assertEqual(report["failed_listeners"], 2)
        self.assertEqual(report["errors_by_type"], {"ValueError": 2})

    def test_json_success_page_is_not_accepted_as_stream_audio(self):
        report = run_load_test(
            "https://stream.rf983.com/live", listeners=1,
            opener=lambda *_args, **_kwargs: FakeResponse("application/json"),
            clock=lambda: 1.0,
        )
        self.assertFalse(report["ok"])
        self.assertEqual(report["successful_listeners"], 0)

    def test_malformed_audio_content_types_are_not_accepted(self):
        for media_type in ("audio/", "audio /mpeg", "audio/mpeg junk", "/mpeg", "audio\\n/mpeg", "audio/mpeg; charset=utf-8", " Audio/mpeg", "Audio/MPEG", "application/ogg; charset=utf-8"):
            with self.subTest(media_type=media_type):
                report = run_load_test(
                    "https://stream.rf983.com/live", listeners=1,
                    opener=lambda *_args, _type=media_type, **_kwargs: FakeResponse(_type),
                    clock=lambda: 1.0,
                )
                self.assertFalse(report["ok"])
                self.assertEqual(report["successful_listeners"], 0)

    def test_missing_content_type_is_not_accepted(self):
        class MissingTypeResponse(FakeResponse):
            def __init__(self):
                self.headers = {}
                self.payload = b"bytes"

        report = run_load_test(
            "https://stream.rf983.com/live", listeners=1,
            opener=lambda *_args, **_kwargs: MissingTypeResponse(),
            clock=lambda: 1.0,
        )
        self.assertFalse(report["ok"])

    def test_audio_application_types_are_accepted(self):
        for media_type in ("application/ogg", "application/x-ogg", "audio/aac"):
            with self.subTest(media_type=media_type):
                report = run_load_test(
                    "https://stream.rf983.com/live", listeners=1,
                    opener=lambda *_args, **_kwargs: FakeResponse(media_type),
                    clock=lambda: 1.0,
                )
                self.assertTrue(report["ok"])


    def test_generic_binary_content_type_is_not_accepted_as_audio(self):
        report = run_load_test(
            "https://stream.rf983.com/live", listeners=1,
            opener=lambda *_args, **_kwargs: FakeResponse("application/octet-stream"),
            clock=lambda: 1.0,
        )
        self.assertFalse(report["ok"])
        self.assertEqual(report["successful_listeners"], 0)
        self.assertEqual(report["failed_listeners"], 1)

    def test_listener_count_is_bounded(self):
        with self.assertRaises(ValueError):
            run_load_test("https://stream.rf983.com/live", listeners=101)

    def test_only_canonical_https_urls_are_accepted(self):
        invalid_urls = (
            "http://stream.rf983.com/live",
            "https://user:secret@stream.rf983.com/live",
            "https://stream.rf983.com:8443/live",
            "https://stream.rf983.com:0/live",
            "https://stream.rf983.com/live?token=secret",
            "https://stream.rf983.com/live#fragment",
            "https:///live",
            "https://stream.rf983.com:invalid/live",
            " https://stream.rf983.com/live",
        )
        for url in invalid_urls:
            with self.subTest(url=url), self.assertRaises(ValueError):
                run_load_test(url)

    def test_invalid_url_is_rejected(self):
        with self.assertRaises(ValueError):
            run_load_test("file:///tmp/audio")

    def test_read_size_is_bounded(self):
        with self.assertRaises(ValueError):
            run_load_test("https://stream.rf983.com/live", read_bytes=0)

    def test_timeout_must_be_finite_and_bounded(self):
        for timeout in (0, -1, float("inf"), float("nan"), 61):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                run_load_test("https://stream.rf983.com/live", timeout=timeout)


    def test_mixed_public_and_private_dns_answers_fail_closed(self):
        resolver = lambda *_args, **_kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443)),
        ]
        with self.assertRaisesRegex(ValueError, "globally routable"):
            run_load_test("https://stream.rf983.com/live", resolver=resolver)

    def test_empty_dns_answer_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "globally routable"):
            run_load_test("https://stream.rf983.com/live",
                          resolver=lambda *_args, **_kwargs: [])

    def test_non_global_literal_ip_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "non-global"):
            run_load_test("https://127.0.0.1/live")

    def test_redirect_to_host_with_private_dns_is_rejected(self):
        handler = _SameOriginHTTPSRedirectHandler(
            "https://stream.rf983.com/live",
            resolver=lambda *_args, **_kwargs: [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.8", 443))
            ],
        )
        request = __import__("urllib.request", fromlist=["Request"]).Request(
            "https://stream.rf983.com/live"
        )
        self.assertIsNone(handler.redirect_request(
            request, None, 302, "Found", {}, "/radio.mp3"
        ))

    def test_redirect_handler_rejects_cross_origin_and_downgrade(self):
        handler = _SameOriginHTTPSRedirectHandler("https://stream.rf983.com/live")
        request = __import__("urllib.request", fromlist=["Request"]).Request(
            "https://stream.rf983.com/live"
        )
        self.assertIsNone(handler.redirect_request(
            request, None, 302, "Found", {}, "https://evil.example/collect"
        ))
        self.assertIsNone(handler.redirect_request(
            request, None, 302, "Found", {}, "http://stream.rf983.com/live"
        ))

    def test_redirect_handler_allows_same_origin_https_path(self):
        handler = _SameOriginHTTPSRedirectHandler("https://stream.rf983.com/live")
        request = __import__("urllib.request", fromlist=["Request"]).Request(
            "https://stream.rf983.com/live"
        )
        redirected = handler.redirect_request(
            request, None, 302, "Found", {}, "/radio.mp3"
        )
        self.assertEqual(redirected.full_url, "https://stream.rf983.com/radio.mp3")

    def test_private_report_is_atomic_owner_only_and_valid_json(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "private" / "listener-report.json"
            write_private_report(target, {"ok": True, "successful_listeners": 3})
            self.assertEqual(json_load(target), {"ok": True, "successful_listeners": 3})
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
            self.assertEqual(list(target.parent.glob("*.tmp")), [])

    def test_private_report_support_check_survives_wrapped_os_open(self):
        # Instrumentation may wrap os.open after module import. The platform
        # capability snapshot must not be invalidated by that wrapper.
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "private" / "listener-report.json"
            with patch("listener_load_test.os.open", wraps=os.open):
                write_private_report(target, {"ok": True, "instrumented": True})
            self.assertEqual(
                json_load(target), {"ok": True, "instrumented": True}
            )

    def test_report_rejects_relative_path(self):
        with self.assertRaisesRegex(ValueError, "absolute"):
            write_private_report("relative/report.json", {"ok": True})

    def test_report_rejects_symlink_target(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            actual = root / "actual.json"
            actual.write_text("keep", encoding="utf-8")
            link = root / "link.json"
            link.symlink_to(actual)
            with self.assertRaisesRegex(ValueError, "symbolic links"):
                write_private_report(link, {"ok": True})
            self.assertEqual(actual.read_text(encoding="utf-8"), "keep")

    def test_report_rejects_symlinked_parent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            actual = root / "actual"
            actual.mkdir()
            link = root / "linked"
            link.symlink_to(actual, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "symbolic links"):
                write_private_report(link / "report.json", {"ok": True})

    def test_report_rejects_hard_link_target(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original = root / "original.json"
            original.write_text("keep", encoding="utf-8")
            linked = root / "linked.json"
            os.link(original, linked)
            with self.assertRaisesRegex(ValueError, "hard links"):
                write_private_report(linked, {"ok": True})
            self.assertEqual(original.read_text(encoding="utf-8"), "keep")

    def test_cli_prefers_canonical_public_stream_environment_variable(self):
        with patch.dict(os.environ, {
            "RF983_PUBLIC_STREAM_URL": "https://canonical.example/live",
            "STREAM_URL": "https://legacy.example/live",
        }, clear=True), patch("sys.argv", ["listener_load_test"]), patch(
            "listener_load_test.run_load_test",
            return_value={"ok": True, "attempted_listeners": 1},
        ) as runner:
            self.assertEqual(main(), 0)
            self.assertEqual(runner.call_args.args[0], "https://canonical.example/live")

    def test_cli_reports_failure_when_private_report_cannot_be_written(self):
        with patch.dict(os.environ, {"RF983_PUBLIC_STREAM_URL": "https://stream.rf983.com/live"}, clear=True), patch(
            "sys.argv", ["listener_load_test", "--report", "/nonexistent-parent/report.json"]
        ), patch("listener_load_test.run_load_test", return_value={"ok": True}), patch(
            "listener_load_test.write_private_report", side_effect=OSError("denied")
        ), patch("sys.stderr"):
            self.assertEqual(main(), 1)


def json_load(path):
    import json
    return json.loads(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
