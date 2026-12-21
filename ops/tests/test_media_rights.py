import json
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path

from media_rights import audit_rights


class MediaRightsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.database = self.root / "automation.sqlite3"
        self.registry = self.root / "rights.json"
        with sqlite3.connect(self.database) as db:
            db.executescript("""
                CREATE TABLE tracks(id TEXT, path TEXT, enabled INTEGER);
                CREATE TABLE news(id TEXT, media_path TEXT, enabled INTEGER);
                INSERT INTO tracks VALUES('t1', 'music/song.mp3', 1);
                INSERT INTO tracks VALUES('t2', 'music/disabled.mp3', 0);
                INSERT INTO news VALUES('n1', 'news/bulletin.mp3', 1);
            """)

    def tearDown(self):
        self.temp.cleanup()

    def entry(self, path):
        return {"path": path, "rights_holder": "Example label",
                "licence_id": "LIC-001", "evidence_ref": "contracts/LIC-001.pdf",
                "status": "active", "valid_from": "2026-01-01",
                "valid_until": "2027-12-31", "permitted_uses": ["broadcast"],
                "territories": ["IN"]}

    def write_registry(self, assets):
        self.registry.write_text(json.dumps({"schema_version": 1, "assets": assets}),
                                 encoding="utf-8")

    def test_valid_enabled_assets_pass(self):
        self.write_registry([self.entry("music/song.mp3"), self.entry("news/bulletin.mp3")])
        report = audit_rights(self.database, self.registry, as_of=date(2026, 12, 21))
        self.assertTrue(report["ok"])
        self.assertEqual(report["summary"]["enabled_assets"], 2)
        self.assertEqual(report["summary"]["assets_with_rights_records"], 2)

    def test_missing_record_fails_closed(self):
        self.write_registry([self.entry("music/song.mp3")])
        report = audit_rights(self.database, self.registry)
        self.assertFalse(report["ok"])
        self.assertIn("rights_evidence_missing", [x["code"] for x in report["findings"]])

    def test_expired_rights_fail(self):
        item = self.entry("music/song.mp3")
        item["valid_until"] = "2026-01-01"
        self.write_registry([item, self.entry("news/bulletin.mp3")])
        report = audit_rights(self.database, self.registry, as_of=date(2026, 12, 21))
        self.assertIn("rights_expired", [x["code"] for x in report["findings"]])

    def test_territory_and_broadcast_scope_are_required(self):
        music = self.entry("music/song.mp3")
        music["territories"] = ["US"]
        music["permitted_uses"] = ["personal"]
        self.write_registry([music, self.entry("news/bulletin.mp3")])
        report = audit_rights(self.database, self.registry)
        codes = [x["code"] for x in report["findings"]]
        self.assertIn("territory_not_covered", codes)
        self.assertIn("broadcast_use_not_permitted", codes)

    def test_path_traversal_and_duplicate_entries_are_rejected(self):
        bad = self.entry("../outside.mp3")
        good = self.entry("music/song.mp3")
        self.write_registry([bad, good, good, self.entry("news/bulletin.mp3")])
        report = audit_rights(self.database, self.registry)
        codes = [x["code"] for x in report["findings"]]
        self.assertIn("invalid_registry_path", codes)
        self.assertIn("duplicate_registry_entry", codes)

    def test_unreferenced_record_is_warning(self):
        self.write_registry([self.entry("music/song.mp3"), self.entry("news/bulletin.mp3"),
                             self.entry("archive/old.mp3")])
        report = audit_rights(self.database, self.registry)
        self.assertTrue(report["ok"])
        self.assertEqual(report["summary"]["warnings"], 1)

    def test_invalid_schema_fails(self):
        self.registry.write_text('{"schema_version": 99, "assets": []}', encoding="utf-8")
        with self.assertRaises(ValueError):
            audit_rights(self.database, self.registry)

    def test_invalid_territory_fails(self):
        self.write_registry([])
        with self.assertRaises(ValueError):
            audit_rights(self.database, self.registry, territory="India")


if __name__ == "__main__":
    unittest.main()
