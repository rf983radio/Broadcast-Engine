import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

class EngineApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        os.environ["RF983_DATA_DIR"] = cls.tmp.name
        os.environ["RF983_OPERATOR_TOKEN"] = "test-token"
        os.environ["RF983_HOST"] = "127.0.0.1"
        os.environ["RF983_PORT"] = "18783"
        import server
        cls.server_module = server
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 18783), server.Handler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = "http://127.0.0.1:18783"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.tmp.cleanup()

    def request(self, path, method="GET", payload=None, auth=True):
        data = None if payload is None else json.dumps(payload).encode()
        headers = {"Authorization": "Bearer test-token"} if auth else {}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urlopen(req) as response:
                return response.status, json.loads(response.read())
        except HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_health_and_metadata(self):
        status, health = self.request("/health")
        self.assertEqual(status, 200)
        self.assertEqual(health["audio_pipeline"], "not_connected")
        self.assertEqual(self.request("/api/now-playing")[0], 200)

    def test_operator_auth_required(self):
        status, _ = self.request("/api/playlists", "POST", {"name": "Test"}, auth=False)
        self.assertEqual(status, 401)

    def test_playlist_create_and_persist(self):
        status, result = self.request("/api/playlists", "POST", {"name": "World Mix", "track_ids": []})
        self.assertEqual(status, 201)
        self.assertEqual(result["item"]["name"], "World Mix")
        self.assertEqual(self.request("/api/playlists")[1]["items"][0]["name"], "World Mix")

    def test_invalid_playlist_track_ids_rejected(self):
        status, _ = self.request("/api/playlists", "POST", {"name": "Bad", "track_ids": "not-list"})
        self.assertEqual(status, 400)

    def test_news_is_marked_malayalam(self):
        status, result = self.request("/api/news", "POST", {
            "title": "വാർത്ത", "media_path": "news/item.mp3", "scheduled_at": "2026-12-20T18:00:00+05:30"
        })
        self.assertEqual(status, 201)
        self.assertEqual(result["item"]["language"], "ml")

if __name__ == "__main__":
    unittest.main()
