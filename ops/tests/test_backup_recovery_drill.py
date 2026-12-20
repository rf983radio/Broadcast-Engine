import json
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backup_bundle import create_bundle
from backup_recovery_drill import run_recovery_drill


class BackupRecoveryDrillTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state = self.root / "state.json"
        self.database = self.root / "automation.sqlite3"
        self.backups = self.root / "backups"
        self.state.write_text(json.dumps({"now_playing": {"title": "Fixture"}}),
                              encoding="utf-8")
        with sqlite3.connect(self.database) as connection:
            connection.execute("CREATE TABLE tracks(id TEXT PRIMARY KEY, title TEXT)")
            connection.execute("INSERT INTO tracks VALUES('track-1', 'Fixture track')")
        self.bundle = create_bundle(self.state, self.database, self.backups)

    def tearDown(self):
        self.tmp.cleanup()

    def test_valid_bundle_completes_isolated_restore(self):
        report = run_recovery_drill(self.bundle)
        self.assertTrue(report["ok"])
        self.assertEqual(report["scope"], "isolated_temporary_restore")
        self.assertEqual(report["summary"]["failed"], 0)
        names = {item["name"] for item in report["checks"]}
        self.assertEqual(names, {
            "isolated_restore",
            "restored_state_json",
            "restored_sqlite_integrity",
            "restored_file_permissions",
        })

    def test_drill_does_not_change_original_state_or_database(self):
        original_state = self.state.read_bytes()
        with sqlite3.connect(self.database) as connection:
            original_title = connection.execute(
                "SELECT title FROM tracks WHERE id='track-1'"
            ).fetchone()[0]
        report = run_recovery_drill(self.bundle)
        self.assertTrue(report["ok"])
        self.assertEqual(self.state.read_bytes(), original_state)
        with sqlite3.connect(self.database) as connection:
            self.assertEqual(
                connection.execute("SELECT title FROM tracks WHERE id='track-1'").fetchone()[0],
                original_title,
            )

    def test_tampered_bundle_fails_closed(self):
        tampered = self.backups / "tampered.zip"
        with zipfile.ZipFile(self.bundle) as source, zipfile.ZipFile(tampered, "w") as target:
            for name in source.namelist():
                data = source.read(name)
                if name == "state.json":
                    data = b'{"tampered":true}'
                target.writestr(name, data)
        report = run_recovery_drill(tampered)
        self.assertFalse(report["ok"])
        self.assertEqual(report["summary"]["failed"], 1)
        self.assertEqual(report["checks"][0]["name"], "isolated_restore")

    def test_missing_bundle_returns_redacted_failure(self):
        missing = self.root / "not-present.zip"
        report = run_recovery_drill(missing)
        rendered = json.dumps(report)
        self.assertFalse(report["ok"])
        self.assertNotIn(str(missing), rendered)
        self.assertIn("no production target was used", rendered)

    def test_invalid_archive_is_reported_not_raised(self):
        invalid = self.root / "invalid.zip"
        invalid.write_text("not a zip", encoding="utf-8")
        report = run_recovery_drill(invalid)
        self.assertFalse(report["ok"])
        self.assertEqual(report["summary"]["failed"], 1)


if __name__ == "__main__":
    unittest.main()
