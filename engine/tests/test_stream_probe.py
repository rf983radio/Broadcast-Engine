import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stream_probe import probe_stream


class Handler(BaseHTTPRequestHandler):
    payload = b"\xff\xfb\x90\x64" + (b"\x00" * 4092)
    status = 200
    content_type = "audio/mpeg"

    def do_GET(self):
        self.send_response(self.status)
        self.send_header("Content-Type", self.content_type)
        self.end_headers()
        self.wfile.write(self.payload)

    def log_message(self, *_args):
        pass


class StreamProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}/radio"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_audio_stream_and_mp3_frame(self):
        result = probe_stream(self.url, max_bytes=4096)
        self.assertTrue(result["ok"])
        self.assertTrue(result["mp3_frame_detected"])
        self.assertEqual(result["content_type"], "audio/mpeg")
        self.assertEqual(result["bytes_received"], 4096)
        self.assertNotIn("audio", result)

    def test_non_audio_payload_is_rejected(self):
        Handler.content_type = "text/html"
        Handler.payload = b"<html>not a stream</html>"
        try:
            result = probe_stream(self.url)
            self.assertFalse(result["ok"])
            self.assertFalse(result["mp3_frame_detected"])
        finally:
            Handler.content_type = "audio/mpeg"
            Handler.payload = b"\xff\xfb\x90\x64" + (b"\x00" * 4092)

    def test_invalid_urls_and_sample_bounds(self):
        for url in ("ftp://example.com/radio", "http://user:pass@example.com/radio"):
            with self.assertRaises(ValueError):
                probe_stream(url)
        with self.assertRaises(ValueError):
            probe_stream(self.url, max_bytes=0)

    def test_http_error_is_reported_without_body(self):
        Handler.status = 503
        try:
            result = probe_stream(self.url)
            self.assertFalse(result["ok"])
            self.assertEqual(result["status"], 503)
        finally:
            Handler.status = 200


if __name__ == "__main__":
    unittest.main()
