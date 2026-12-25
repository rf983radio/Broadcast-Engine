import base64
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
from urllib.parse import urlparse, parse_qs
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from icecast_metadata import update_icecast_metadata

class Handler(BaseHTTPRequestHandler):
    seen = None
    def do_GET(self):
        Handler.seen = (self.path, self.headers.get("Authorization"))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")
    def log_message(self, *_args):
        pass

class IcecastMetadataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.server.server_port
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
    def test_metadata_update_uses_mount_and_basic_auth(self):
        result = update_icecast_metadata(f"icecast://source:secret@127.0.0.1:{self.port}/rf983",
                                         "admin", "admin-secret", "Test Song", "Test Artist")
        self.assertTrue(result["ok"])
        path, auth = Handler.seen
        query = parse_qs(urlparse(path).query)
        self.assertEqual(query["mount"], ["/rf983"])
        self.assertEqual(query["song"], ["Test Song - Test Artist"])
        expected = "Basic " + base64.b64encode(b"admin:admin-secret").decode()
        self.assertEqual(auth, expected)
        self.assertNotIn("secret", str(result))
    def test_invalid_source_and_missing_credentials_rejected(self):
        with self.assertRaises(ValueError):
            update_icecast_metadata("https://example.com/radio", "admin", "pw", "Song")
        with self.assertRaises(ValueError):
            update_icecast_metadata(f"icecast://source:secret@127.0.0.1:{self.port}/rf983", "", "", "Song")

if __name__ == "__main__":
    unittest.main()