import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from content_governance_preflight import run_preflight


class ContentGovernancePreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.media = self.root / "media"
        self.media.mkdir()
        self.database = self.root / "automation.sqlite3"
        (self.media / "song.mp3").write_bytes(b"synthetic")
        with sqlite3.connect(self.database) as db:
            db.executescript("""
                CREATE TABLE tracks(id TEXT,path TEXT,enabled INTEGER);
                CREATE TABLE news(id TEXT,media_path TEXT,enabled INTEGER);
                INSERT INTO tracks VALUES('track-1','song.mp3',1);
            """)

    def test_empty_governance_registry_fails_closed(self):
        result = run_preflight(self.database, self.media)
        self.assertFalse(result["ok"])
        self.assertTrue(result["failures"])

    def test_unavailable_database_fails_closed(self):
        result = run_preflight(self.root / "missing" / "db.sqlite3", self.media)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "content_governance_preflight_unavailable")


if __name__ == "__main__":
    unittest.main()
