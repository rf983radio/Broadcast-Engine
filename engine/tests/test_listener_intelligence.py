import json
import sqlite3
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from listener_intelligence import ListenerStore, extract_listener_count, fetch_listener_count, _safe_local_status_url


class ListenerIntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "listeners.sqlite3"
        self.store = ListenerStore(self.path, retention_days=2)

    def tearDown(self):
        self.tmp.cleanup()

    def test_extracts_only_matching_mount_count(self):
        payload = {"icestats": {"source": [
            {"mount": "/other", "listeners": 99},
            {"mount": "/rf983.mp3", "listeners": 7, "listener": [{"IP": "203.0.113.1"}]}
        ]}}
        self.assertEqual(extract_listener_count(payload, "/rf983.mp3"), 7)

    def test_rejects_missing_duplicate_and_invalid_counts(self):
        with self.assertRaises(ValueError):
            extract_listener_count({"icestats": {"source": []}}, "/rf983.mp3")
        with self.assertRaises(ValueError):
            extract_listener_count({"icestats": {"source": [
                {"mount": "/rf983.mp3", "listeners": 1},
                {"mount": "/rf983.mp3", "listeners": 2}
            ]}}, "/rf983.mp3")
        with self.assertRaises(ValueError):
            extract_listener_count({"icestats": {"source": {"mount": "/rf983.mp3", "listeners": True}}}, "/rf983.mp3")

    def test_only_loopback_stats_endpoint_allowed(self):
        self.assertEqual(_safe_local_status_url("http://127.0.0.1:8000/status-json.xsl"),
                         "http://127.0.0.1:8000/status-json.xsl")
        for url in ("https://example.com/status-json.xsl",
                    "http://127.0.0.1:8000/status?token=x",
                    "http://user:pass@127.0.0.1:8000/status-json.xsl"):
            with self.assertRaises(ValueError):
                _safe_local_status_url(url)

    def test_status_endpoint_redirect_is_not_followed(self):
        class RedirectHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", "http://example.com/status-json.xsl")
                self.end_headers()
            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/status-json.xsl"
            with self.assertRaises(RuntimeError):
                fetch_listener_count(url, "/rf983.mp3")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_records_and_summarizes_aggregate_samples(self):
        now = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
        self.store.record(3, now - timedelta(hours=2))
        self.store.record(8, now - timedelta(hours=1))
        self.store.record(4, now)
        report = self.store.summary(hours=24, now=now)
        self.assertEqual(report["current_listeners"], 4)
        self.assertEqual(report["peak_listeners"], 8)
        self.assertEqual(report["average_listeners"], 5)
        self.assertEqual(report["sample_count"], 3)
        self.assertFalse(report["privacy"]["stores_ip_addresses"])
        self.assertNotIn("203.0.113.1", json.dumps(report))

    def test_retention_prunes_old_samples(self):
        now = datetime.now(timezone.utc)
        self.store.record(1, now - timedelta(days=4))
        self.store.record(2, now)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM listener_samples").fetchone()[0], 1)
        self.store.record(3, now + timedelta(seconds=1))
        report = self.store.summary(hours=24, now=now + timedelta(seconds=1))
        self.assertEqual(report["sample_count"], 2)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM listener_samples").fetchone()[0], 2)

    def test_rejects_naive_timestamps_and_bad_ranges(self):
        with self.assertRaises(ValueError):
            self.store.record(1, datetime(2026, 1, 1))
        with self.assertRaises(ValueError):
            self.store.summary(hours=0)
        with self.assertRaises(ValueError):
            self.store.record(True)


if __name__ == "__main__":
    unittest.main()
