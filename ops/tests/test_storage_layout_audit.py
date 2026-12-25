import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from storage_layout_audit import audit_storage_layout


class StorageLayoutAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data = self.root / "var" / "lib" / "rf983"
        self.media = self.data / "media"
        self.backups = self.root / "var" / "backups" / "rf983"
        self.media_backups = self.backups / "media"
        for path in (self.data, self.media, self.backups, self.media_backups):
            path.mkdir(parents=True)
        self.database = self.data / "automation.sqlite3"
        self.paths = {"data": self.data, "media": self.media,
                      "database": self.database, "backups": self.backups,
                      "media_backups": self.media_backups}

    def tearDown(self):
        self.tmp.cleanup()

    def test_complete_layout_passes_without_creating_database(self):
        report = audit_storage_layout(self.paths, min_free_bytes=0)
        self.assertTrue(report["ready"])
        self.assertFalse(self.database.exists())
        item = next(x for x in report["checks"] if x["name"] == "database_file")
        self.assertTrue(item["ok"])
        self.assertIn("not created yet", item["detail"])

    def test_existing_regular_database_is_reported(self):
        self.database.write_bytes(b"sqlite placeholder")
        report = audit_storage_layout(self.paths, min_free_bytes=0)
        self.assertTrue(report["ready"])
        self.assertEqual(report["storage"]["database"]["bytes"], len(b"sqlite placeholder"))

    def test_missing_directory_fails_closed(self):
        self.media_backups.rmdir()
        report = audit_storage_layout(self.paths, min_free_bytes=0)
        item = next(x for x in report["checks"] if x["name"] == "media_backups")
        self.assertFalse(item["ok"])
        self.assertIn("directory_unavailable", item["problems"])

    def test_symlink_component_is_rejected(self):
        real = self.root / "real-media"
        real.mkdir()
        link = self.root / "media-link"
        try:
            link.symlink_to(real, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        self.paths["media"] = link
        report = audit_storage_layout(self.paths, min_free_bytes=0)
        item = next(x for x in report["checks"] if x["name"] == "media")
        self.assertFalse(item["ok"])
        self.assertIn("path_contains_symbolic_link", item["problems"])

    def test_non_regular_database_is_rejected(self):
        self.database.mkdir()
        report = audit_storage_layout(self.paths, min_free_bytes=0)
        item = next(x for x in report["checks"] if x["name"] == "database_file")
        self.assertFalse(item["ok"])
        self.assertIn("database_not_regular_file", item["problems"])

    def test_free_space_threshold_fails_when_unavailable_capacity_is_low(self):
        report = audit_storage_layout(self.paths, min_free_bytes=10**30)
        self.assertFalse(report["ready"])
        self.assertTrue(any("free_space_below_minimum" in item.get("problems", [])
                            for item in report["checks"]))

    def test_negative_capacity_threshold_rejected(self):
        with self.assertRaises(ValueError):
            audit_storage_layout(self.paths, min_free_bytes=-1)

    def test_unknown_path_role_rejected(self):
        with self.assertRaises(ValueError):
            audit_storage_layout({"unknown": self.root}, min_free_bytes=0)

    def test_same_filesystem_backup_is_warning_not_false_separation(self):
        report = audit_storage_layout(self.paths, min_free_bytes=0)
        warnings = [item for item in report["checks"] if item.get("warning")]
        self.assertGreaterEqual(len(warnings), 1)
        self.assertTrue(all(item["ok"] for item in warnings))

    def test_audit_does_not_modify_existing_permissions_or_contents(self):
        self.database.write_bytes(b"preserve me")
        before_mode = self.data.stat().st_mode
        report = audit_storage_layout(self.paths, min_free_bytes=0)
        self.assertTrue(report["ready"])
        self.assertEqual(self.database.read_bytes(), b"preserve me")
        self.assertEqual(self.data.stat().st_mode, before_mode)


    def test_strict_launch_mode_fails_when_state_and_media_backups_share_filesystem(self):
        report = audit_storage_layout(
            self.paths, min_free_bytes=0, require_separate_backups=True
        )
        self.assertFalse(report["ready"])
        self.assertEqual(report["failed"], 2)
        self.assertEqual(report["warnings"], 0)
        self.assertTrue(report["separate_backup_filesystems_required"])
        checks = {
            item["name"]: item for item in report["checks"]
            if item["name"].endswith("_backup_filesystem_separation")
        }
        self.assertEqual(
            set(checks),
            {"data_backup_filesystem_separation", "media_backup_filesystem_separation"},
        )
        self.assertTrue(all(not item["ok"] for item in checks.values()))

    def test_separate_backup_requirement_must_be_boolean(self):
        with self.assertRaisesRegex(ValueError, "must be boolean"):
            audit_storage_layout(self.paths, min_free_bytes=0, require_separate_backups=1)


if __name__ == "__main__":
    unittest.main()
